package rbaccheck

import (
	"os/exec"
	"strings"
	"testing"

	appsv1 "k8s.io/api/apps/v1"
	corev1 "k8s.io/api/core/v1"
	"sigs.k8s.io/yaml"
)

const productionValues = "../../../deploy/helm/kubecost-auto-hpa/values-production.yaml"

func deployedPod(t *testing.T, manifest, component string) corev1.PodSpec {
	t.Helper()
	for _, part := range strings.Split(manifest, "\n---") {
		var deployment appsv1.Deployment
		if err := yaml.Unmarshal([]byte(part), &deployment); err != nil {
			t.Fatal(err)
		}
		if deployment.Kind == "Deployment" && deployment.Spec.Template.Labels["app.kubernetes.io/component"] == component {
			return deployment.Spec.Template.Spec
		}
	}
	t.Fatalf("missing deployment for %s", component)
	return corev1.PodSpec{}
}

func podEnvironment(pod corev1.PodSpec) map[string]corev1.EnvVar {
	env := map[string]corev1.EnvVar{}
	for _, entry := range pod.Containers[0].Env {
		env[entry.Name] = entry
	}
	return env
}

func TestProductionEngineRequiresStrictAuthTenantAndRedis(t *testing.T) {
	manifest := render(t, "-f", productionValues)
	engine := deployedPod(t, manifest, "engine")
	env := podEnvironment(engine)
	for key, want := range map[string]string{"KUBECOST_ENV": "production", "RATE_LIMIT_REQUIRE_REDIS": "true", "ENGINE_TOKEN_TENANT_ID": "default-tenant"} {
		if env[key].Value != want {
			t.Errorf("%s must be %q", key, want)
		}
	}
	if env["ENGINE_TOKEN"].ValueFrom == nil || env["ENGINE_TOKEN"].ValueFrom.SecretKeyRef == nil {
		t.Fatal("production token must come from a Secret")
	}
	redis := deployedPod(t, manifest, "redis")
	if !strings.Contains(strings.Join(redis.Containers[0].Args, " "), "--maxmemory-policy noeviction") {
		t.Fatal("quota counters must not be evicted under memory pressure")
	}
	for _, test := range []struct{ value, reason string }{
		{"auth.engine.secretName=", "auth.engine.secretName"},
		{"auth.engine.tenantId=", "auth.engine.tenantId"},
		{"engine.persistence.enabled=false", "persistent SQLite or PostgreSQL"},
		{"redis.enabled=false", "requires bundled Redis"},
		{"redis.maxmemoryPolicy=allkeys-lru", "noeviction"},
		{"redis.persistence.enabled=false", "persistent AOF"},
		{"redis.persistence.appendFsync=everysec", "persistent AOF"},
	} {
		t.Run(test.value, func(t *testing.T) {
			out, err := exec.Command("helm", "template", "r", "../../../deploy/helm/kubecost-auto-hpa", "-f", productionValues, "--set", test.value).CombinedOutput()
			if err == nil || !strings.Contains(string(out), test.reason) {
				t.Fatalf("unsafe production configuration accepted or wrong failure: %v\n%s", err, out)
			}
		})
	}
}

func TestProductionRedisDurabilityAndSingleWriterVolume(t *testing.T) {
	manifest := render(t, "-f", productionValues)
	pod := deployedPod(t, manifest, "redis")
	if !strings.HasPrefix(pod.Containers[0].Image, "ghcr.io/santidelacarrera/kubecost-auto-hpa-redis:") {
		t.Fatal("production must select the release's patched Redis image")
	}
	args := strings.Join(pod.Containers[0].Args, " ")
	if !strings.Contains(args, "--appendonly yes") || !strings.Contains(args, "--appendfsync always") {
		t.Fatal("production quotas require synchronous append-only persistence")
	}
	claim := ""
	for _, volume := range pod.Volumes {
		if volume.Name == "redis-data" && volume.PersistentVolumeClaim != nil {
			claim = volume.PersistentVolumeClaim.ClaimName
		}
	}
	if claim == "" {
		t.Fatal("persistent Redis needs a durable data claim")
	}
	found := false
	for _, part := range strings.Split(manifest, "\n---") {
		var deployment appsv1.Deployment
		if err := yaml.Unmarshal([]byte(part), &deployment); err != nil {
			t.Fatal(err)
		}
		if deployment.Kind == "Deployment" && deployment.Spec.Template.Labels["app.kubernetes.io/component"] == "redis" && deployment.Spec.Strategy.Type != appsv1.RecreateDeploymentStrategyType {
			t.Fatal("Redis must stop its old writer before reusing the RWO volume")
		}
		var pvc corev1.PersistentVolumeClaim
		if err := yaml.Unmarshal([]byte(part), &pvc); err != nil {
			t.Fatal(err)
		}
		if pvc.Kind == "PersistentVolumeClaim" && pvc.Name == claim {
			found = pvc.Annotations["helm.sh/resource-policy"] == "keep"
		}
	}
	if !found {
		t.Fatal("Redis data must survive Helm uninstall/rollback")
	}
	postgres := render(t, "-f", productionValues, "--set", "engine.postgres.secretName=postgres")
	for _, part := range strings.Split(postgres, "\n---") {
		var pvc corev1.PersistentVolumeClaim
		if err := yaml.Unmarshal([]byte(part), &pvc); err != nil {
			t.Fatal(err)
		}
		if pvc.Kind == "PersistentVolumeClaim" && strings.HasSuffix(pvc.Name, "-engine") {
			t.Fatal("PostgreSQL mode must not allocate an unused SQLite volume")
		}
	}
}

func TestProductionExternalRedisURLComesFromSecret(t *testing.T) {
	manifest := render(t, "-f", productionValues, "--set", "redis.enabled=false", "--set", "redis.external.addr=redis.example:6379", "--set", "telemetry.redisUrlSecret.name=redis-credentials")
	env := podEnvironment(deployedPod(t, manifest, "engine"))
	url := env["REDIS_URL"]
	if url.Value != "" || url.ValueFrom == nil || url.ValueFrom.SecretKeyRef == nil || url.ValueFrom.SecretKeyRef.Name != "redis-credentials" || url.ValueFrom.SecretKeyRef.Key != "url" {
		t.Fatalf("Redis credentials must come from the configured Secret: %+v", url)
	}
}

func TestOperatorCannotReadEngineServerPrivateKey(t *testing.T) {
	for _, mutual := range []bool{false, true} {
		args := []string{"--set", "tls.engine.secretName=server-identity"}
		if mutual {
			args = append(args, "--set", "tls.engine.clientSecretName=operator-identity")
		}
		pod := deployedPod(t, render(t, args...), "operator")
		serverMounts := 0
		for _, volume := range pod.Volumes {
			if volume.Secret == nil || volume.Secret.SecretName != "server-identity" {
				continue
			}
			serverMounts++
			if mutual || len(volume.Secret.Items) != 1 || volume.Secret.Items[0].Key != "ca.crt" || volume.Secret.Items[0].Path != "ca.crt" {
				t.Fatalf("operator must never mount the server's private key: %+v", volume.Secret)
			}
		}
		if !mutual && serverMounts != 1 {
			t.Fatal("one-way TLS requires only the server CA bundle")
		}
	}
}
