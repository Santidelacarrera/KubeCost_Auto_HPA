# Revisión de producción — 2026-11-26

Base `8283386dc6d9bced15c3cbeace53b1df67c4e7cd`, con cambios locales.
**Resultado: preparación técnica reforzada y validación local/GKE del motor;
madurez Beta. No se declara producción desatendida ni el roadmap completo.**

El [resumen verificable](evidence/production-20261126/summary.json) conserva
resultados, IDs de imagen, fuentes y hashes de evidencia. Esta revisión continúa
el [cierre local anterior](2026-11-26_PREPARACION_LOCAL.md).

## Correcciones de las nuevas pasadas

- El perfil Helm activa `KUBECOST_ENV=production` y Redis obligatorio. Rechaza
  ausencia de Secret de autenticación, tenant, almacenamiento duradero o Redis.
  El token del operador queda ligado a `auth.engine.tenantId`.
- El operador recibe únicamente su identidad cliente mTLS; en TLS sin certificado
  cliente monta solo `ca.crt`. No recibe la clave privada del servidor.
- Redis de producción usa `noeviction` para que la presión de memoria no elimine
  contadores. URLs externas con credenciales pueden venir de un Secret. La caída
  de Redis provoca 503 en readiness y peticiones autenticadas, conservando health.
- El alta de agentes y otras rutas heredadas usan el tenant ya autenticado cuando
  el cuerpo omite `client_id`; los tenants contradictorios siguen siendo rechazados.
- La caché de webhooks se limita a 4096 eventos. La deduplicación persistida sigue
  funcionando cuando un evento sale de la caché; no se crean cobros en esta prueba.
- Terraform enviaba `dryRun` y `*.replicaCount`, claves que el chart no admite.
  Ahora usa `operator.observeOnly` y `*.replicas`, inicia en observe-only con un
  motor y evita overrides duplicados. Los standbys PostgreSQL no fuerzan un wait
  imposible. Se validó también el render Helm de los valores que produce Terraform.
- CI incorpora el ensayo del perfil de producción y Terraform. La publicación
  exige CI y supply-chain antes de publicar imágenes. La sintaxis pasó actionlint;
  esto todavía no demuestra una ejecución autenticada en GitHub.

## Resultado de las comprobaciones

| Comprobación | Resultado |
|---|---|
| Verificador completo local | 17 checks aprobados; 253 pruebas Python, 0 fallos, 0 errores, 0 omisiones |
| Motor con PostgreSQL y TLS | 210 pruebas; cobertura 85,67 % |
| Go, integración Go/Python, vet y controles de RBAC/Helm | Aprobados |
| Perfil de producción en Kind | mTLS, token, tenant, Redis fail-closed y persistencia; aprobado |
| Evacuación Kind con PDB y recuperación, Alertmanager y cuatro fallos del motor | 6 pruebas aprobadas |
| Restauración PostgreSQL, consola/Redis y persistencia Compose | Aprobados |
| Terraform 1.14.0 | Validación y 2 planes simulados aprobados; sin apply |
| Render de valores Terraform con Helm real | Aprobado en observe-only |
| actionlint, Ruff y comprobación de whitespace | Aprobados |
| SBOM y Trivy de ambas imágenes exactas | Aprobados; 0 HIGH/CRITICAL con corrección disponible |
| GKE 1.36.4 | 5 comprobaciones de solo lectura y 1 prueba controlada del motor aprobadas |

El verificador local está en `.local-validation/production-final-20261126/`;
los artefactos de imagen, en `.local-validation/production-images-20261126/`.
El filtro de Trivy no equivale a ausencia de toda vulnerabilidad ni a un pentest.

## Alcance y limpieza en GKE

Se usó el clúster de laboratorio `kubecost-soak` existente. Se activó Artifact
Registry y se subieron las mismas imágenes verificadas a un registro privado
temporal. La prueba renderizó únicamente los templates del motor, PVC, Redis y
políticas/PDB del namespace; no instaló otro operador ni CRDs globales.

La prueba exigió certificado cliente y Bearer, negó otra organización, evaluó una
petición real, interrumpió únicamente su Redis y comprobó 503. Después reinició
su motor y verificó el registro persistido. Este registro era una fixture del
ensayo; no representa un agente real ni evidencia de ahorro financiero.

Se eliminaron el namespace, su volumen y el registro privado. Se limpiaron las
credenciales temporales del registro y los contenedores/clústeres locales de
prueba. La API Artifact Registry permanece habilitada en el proyecto. El contexto
kubectl predeterminado sigue siendo `kubecost-lab`.

La evidencia está en `.local-validation/production-gke-final-20261126/`. No valida
NetworkPolicy mediante el túnel port-forward, el operador en GKE, evacuación
gestionada, HA PostgreSQL ni comportamiento durante varios días.

## Reintentos conservados

El primer ensayo local del nuevo perfil falló con EOF TLS en el túnel de prueba.
Se separaron las sesiones de rechazo TLS y las positivas, se eliminó la sonda TCP
que abortaba el handshake y se hicieron explícitas las extensiones de certificado.
La pasada local completa posterior fue limpia.

El primer adaptador GKE intentó desactivar el operador con cero réplicas; el chart
lo rechazó correctamente. Se corrigió el adaptador para renderizar solo recursos
del motor. Un mensaje informativo del SDK en stderr interrumpió la primera
limpieza PowerShell; la ejecución final reutilizó y eliminó el registro propio.
Los resultados fallidos permanecen en `.local-validation/production-audit-20261126/`
y `.local-validation/production-gke-20261126/`, con referencia a su limpieza final.

## Pendientes para aceptar producción completa

- CI del contenido actual, protección de rama, publicación, firmas y provenance:
  no hay sesión autenticada de GitHub ni integración conectada. No se creó una
  etiqueta ni se publicó una release.
- AKS: Azure CLI tiene una suscripción activa, pero su inventario de AKS está vacío.
  No se creó infraestructura Azure para sustituir esa aceptación.
- Soak del control plane actual, tráfico productivo, SLO medidos, matriz completa
  del artefacto final, recuperación del servidor PostgreSQL y aceptación de HA.
- Proveedor de pagos en sandbox, ahorro atribuible conciliado con factura y
  evaluación independiente de seguridad/legal y operación financiada.
- Las rutas OpenAPI y formularios aún no acreditan cobertura semántica exhaustiva;
  el plano de control mantiene un solo escritor activo. Redis incluido es volátil
  y reiniciarlo restablece sus ventanas de cuota; la deduplicación de pagos necesita
  almacenamiento duradero.

Las dependencias anteriores no se convierten en aprobadas por repetir pruebas
locales. La instalación reproducible y los límites están en [INSTALL.md](../INSTALL.md)
y [OPERATIONS.md](../OPERATIONS.md).
