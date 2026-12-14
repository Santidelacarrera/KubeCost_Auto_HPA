# Engine HTTP API security

This page describes the security controls of the Python engine's HTTP API (`engine/kubecost_engine`). It moves here, in
English, the detail that used to live in the top-level README. It is a description of the code, not a penetration test or a
certification. Threats and residual risks: [THREAT_MODEL.md](THREAT_MODEL.md). Reporting a vulnerability:
[../SECURITY.md](../SECURITY.md).

## Authentication

* Every private route under `/v1/*` (`GET` and `POST`) requires authentication with one of:
  * `ENGINE_TOKEN`: the machine-to-machine token used by the Go operator;
  * `ENGINE_ADMIN_TOKEN`;
  * a tenant API key `kc_live_*` or `kch_live_*`, managed by `MultiTenantAuthManager` (`engine/kubecost_engine/auth_billing.py`):
    stored as a SHA-256 hash and compared in constant time, with expiry, revocation and rotation. Keys issued through
    `POST /v1/auth/keys` expire after 90 days by default (1 to 365 days accepted); user credentials issued through the users
    API default to 30 days.
* With `KUBECOST_ENV=production`, a missing `ENGINE_TOKEN` never silently enables the unauthenticated demo mode.
* Public routes are limited to `/healthz`, `/health`, `/readyz` and the static assets of `web/`.
* `POST /v1/billing/stripe-webhook` requires a valid `Stripe-Signature` (HMAC-SHA256; any of the `v1` entries Stripe sends
  during a secret rotation may match, and exactly one `t` is required) with a 300-second anti-replay window and idempotency
  by `event_id`. An event already recorded in the database is acknowledged without being applied again, also after a
  restart. There is no fallback secret: if `STRIPE_WEBHOOK_SECRET` is not set, the endpoint fails closed with HTTP 503; a
  database error answers HTTP 500 so Stripe retries. (Billing is not a validated product: see [STATUS.md](STATUS.md).)

## Tenant isolation (BOLA / IDOR)

`X-Tenant-ID` is never accepted as proof of identity on its own. The effective tenant comes from the authenticated credential
(`kc_live_*` / `kch_live_*`, or `ENGINE_TOKEN_TENANT_ID` for the service token) and is checked against `client_id`, `tenant_id`
and the ownership of the resource named in the request (`cluster_id`, `command_id`, `event_id`, `decision_id`). Any cross-tenant
access returns HTTP 403.

## Distributed rate limiting and quotas

`DistributedRateLimiter` (`engine/kubecost_engine/security.py`) keeps atomic counters in Redis (`REDIS_URL`) with Lua scripts.
In multi-replica production it fails closed (HTTP 503) when Redis is unavailable.

| Route category | Default limit | Variable |
|---|---|---|
| `POST /v1/auth/keys` | 10 requests/min per IP | `RATE_LIMIT_AUTH_KEYS_PER_MIN` |
| Compute-intensive: `/v1/evaluate`, `/v1/cluster/binpack`, `POST /v1/gpu/optimize`, `POST /v1/gameday/simulate` | 60 requests/min per tenant, plus a daily quota of 10,000 evaluations per tenant | `RATE_LIMIT_COMPUTE_PER_MIN`, `RATE_LIMIT_DAILY_EVAL_QUOTA` |
| Operator telemetry: `/v1/telemetry/ingest`, `/v1/agents/heartbeat`, `/v1/agents/register` | 600 requests/min per tenant, separate from the other quotas so the reconcile loop is not starved | `RATE_LIMIT_TELEMETRY_PER_MIN` |
| Stripe webhook | 120 requests/min | `RATE_LIMIT_STRIPE_WEBHOOK_PER_MIN` |
| Other `/v1/*` reads | 120 requests/min per tenant | `RATE_LIMIT_GENERAL_PER_MIN` |

Per-IP limits for the telemetry, compute and general categories have their own `*_IP_PER_MIN` variables in `security.py`.
Over the limit, the engine answers HTTP 429 with `Retry-After`, `X-RateLimit-Limit` and `X-RateLimit-Remaining`.

## Input validation and response headers

* `NaN` and `Infinity` are rejected (`math.isfinite`), as are JSON integers outside the signed 64-bit range and numbers that
  overflow to infinity (`1e400`); identifiers are validated, and every JSON body is limited to 1 MiB (HTTP 413), including
  `POST /v1/cluster/binpack`. Malformed or out-of-range input answers HTTP 400, never 500 (a fuzz of every documented
  route's fields is the basis of `engine/tests/test_engine_contract_audit.py`).
* Persistence fails closed: a SQLite or PostgreSQL error answers HTTP 5xx (and `/readyz` 503); it is never reported as an
  empty result or as an already-processed webhook.
* Responses carry `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
  `Cache-Control: no-store`, and `X-Frame-Options` / CSP `frame-ancestors`. `ALLOWED_FRAME_ANCESTORS` allows embedding the
  console in another named origin; without it framing is denied or limited to the same origin.
* HTTP limits (`MAX_WORKERS`, `HTTP_SOCKET_TIMEOUT_SECONDS`) and request-framing rules are described in
  [CONFIGURATION.md](CONFIGURATION.md#engine-http-limits).

## Configuration

* Every environment variable, without real secrets: [`.env.example`](../.env.example).
* TLS / mTLS: `TLS_CERT` / `TLS_KEY` and `TLS_CLIENT_CA` on the engine; `--<backend>-ca-file`, `--<backend>-client-cert` /
  `--<backend>-client-key` and `--<backend>-bearer-token-file` on the Go operator; and
  `deploy/helm/kubecost-auto-hpa/values-production.yaml` in Helm ([INSTALL.md](INSTALL.md#production-values)).
