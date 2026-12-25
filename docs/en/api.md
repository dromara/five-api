# Five API API Reference

Five API exposes three separate credential types. They are never interchangeable.

| Credential | Prefix | Used for | Header |
| --- | --- | --- | --- |
| Tenant or administrator session | JWT from `POST /api/login` | Console and management API | Console: HttpOnly cookie `five_session` plus `X-Five-Console: 1`. Scripts: `Authorization: Bearer <jwt>` |
| Management token | `fmk_` | Scripts calling the management API | `Authorization: Bearer fmk_...` |
| Inference key | `sk-` | Model calls on `/v1/*` | `Authorization: Bearer sk-...` or `x-api-key: sk-...` on `/v1/messages` |

A `sk-` key is rejected by the management API, and a JWT or `fmk_` token is rejected by `/v1/*`. Every response carries `X-Request-ID`; quote it when asking for help.

Base URL in the examples: `https://gateway.example.com`.

## Authentication

### Log in

```bash
curl -s -X POST https://gateway.example.com/api/login \
  -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "..."}'
```

```json
{"access_token": "eyJ...", "expires_in": 3600, "must_change_password": false}
```

- Sessions last `JWT_EXPIRE_MINUTES` (60 by default). There is no refresh token; log in again.
- A temporary password must be changed before anything else: every endpoint except `GET /api/me` and `PUT /api/password` returns `403` with `{"detail": "Password change required"}`.
- Changing a password returns a new JWT and immediately revokes every older one for that account, including management tokens (see below).

### Management tokens for scripts

```bash
# Create one; the plaintext is returned once and never again.
curl -s -X POST https://gateway.example.com/api/tokens \
  -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' \
  -d '{"name": "billing-cron", "expires_in_days": 90, "allowed_ips": ["10.0.0.0/8"], "password": "<your current password>"}'
```

```json
{"id": 3, "name": "billing-cron", "prefix": "fmk_abc123de", "expires_at": "...", "token": "fmk_..."}
```

- A token is a second login for the same platform administrator account; it has exactly that account's permissions. There are no scopes.
- Default lifetime 90 days, maximum 365. Revoke with `DELETE /api/tokens/{id}`.
- Optional IP allowlist (`CIDR` accepted). 600 requests per minute per token.
- It stops working the moment the account is disabled, its password is changed or reset, its role changes, or it is required to change its password.
- Session-only endpoints reject tokens with `403`: `PUT /api/password`, `/api/users*`, `/api/audit/*`, `GET /api/logs/{request_id}/audit`, `/api/settings/metrics-token*`, `/api/tokens*`. These can create accounts, read request bodies or read secrets, so they stay with a person at the console.
- Every management event written by a token carries `detail.token_prefix`, so the audit page shows whether a script or a person made a change.

### Inference keys

Created in the console (`POST /api/keys`) or by a tenant, shown once. Only its SHA-256 hash and an 8-character prefix are stored. Revoking or deleting a key takes effect on the next request.

```bash
curl -s https://gateway.example.com/v1/chat/completions \
  -H "Authorization: Bearer sk-..." -H 'Content-Type: application/json' \
  -d '{"model": "gpt-x", "messages": [{"role": "user", "content": "hello"}]}'
```

## Conventions

### Pagination

List endpoints take `page` (from 1) and `size` (at most 100; 20 by default) and return:

```json
{"total": 132, "items": [...]}
```

Request logs also accept `before_id` as a cursor for deep paging: pass the `id` of the last row you have; `page` is ignored.

### Errors

The management API returns FastAPI's shape:

```json
{"detail": "Key not found"}
```

`/v1/*` returns the protocol of the request. OpenAI endpoints:

```json
{"error": {"message": "Invalid API key", "type": "authentication_error", "code": "invalid_api_key"}}
```

Anthropic endpoints (`/v1/messages`, `/v1/messages/count_tokens`):

```json
{"type": "error", "error": {"type": "authentication_error", "message": "Invalid API key", "code": "invalid_api_key"}}
```

| Status | Meaning |
| --- | --- |
| 400 | Malformed body, or an administrator call that needs an explicit selection (for example a missing `tenant_id`) |
| 401 | Missing or invalid credential, revoked or expired token |
| 403 | Wrong role, disabled tenant, password change required, or a management token on a session-only endpoint |
| 404 | Not found, or a resource of another tenant (scoped queries never confirm that it exists) |
| 409 | Conflict: revoked key, key or token limit reached, unsettled request, duplicate username |
| 422 | Validation failed; the body lists each field |
| 429 | Rate limit; `Retry-After: 60` |
| 500 | Unhandled error |
| 503 | `accounting_unavailable`: the quota counters in Redis cannot be read, so the call is refused rather than served unbilled |

Validation failures from `/v1/*` are reported as `400` in the protocol's own error shape.

### Tenant boundaries

- A tenant reads and writes only its own keys, usage and bills. Another tenant's key id, request id or video returns `404`, not `403`.
- Platform administrators use the same endpoints. Where a tenant is implied, they must pass `tenant_id` explicitly; omitting it returns `400`, and passing a tenant id as a tenant returns `404`.
- The platform's own keys live in a hidden internal tenant (`is_system`) and never appear in tenant lists.
- Request bodies, scan results, AI review and audit reports are platform-only. Tenants get `404` from `/api/logs` and `/api/audit`.

### Rate limits and quota

- Admission checks, in order: key and tenant enabled, model allowed, IP allowed, key RPM then tenant RPM, key TPM then tenant TPM, quota (`quota_used + pending + held`), concurrency.
- `rpm_limit`, `tpm_limit` and `concurrent_limit` accept `-1` for unlimited.
- Quota is USD. `-1` means unlimited. Admission does not lock, so concurrent requests can jointly cross the remaining balance; the excess is charged in full.
- A request whose outcome is unknown keeps its estimated cost occupied until an operator resolves the settlement.

## Inference API

### Chat, text and embeddings

| Endpoint | Notes |
| --- | --- |
| `POST /v1/chat/completions` | OpenAI chat, streaming with `"stream": true` |
| `POST /v1/completions` | Legacy completions |
| `POST /v1/responses` | OpenAI Responses API |
| `POST /v1/embeddings` | Embeddings |
| `POST /v1/rerank` | Rerank |
| `POST /v1/messages` | Anthropic Messages, streaming with `"stream": true` |
| `POST /v1/messages/count_tokens` | Token counting |

The gateway passes the request through to the upstream unchanged; a channel's protocol decides which upstream address serves a given endpoint. An OpenAI-protocol channel may also carry an Anthropic address (`other_base_url`), so one channel serves both clients.

An inference call may send `Idempotency-Key`. If the same key retries with the same value while the first call is still running or has already finished, the gateway returns `409` `duplicate_request` and `x-should-retry: false`, and does not charge again.

```bash
curl -N https://gateway.example.com/v1/chat/completions \
  -H "Authorization: Bearer sk-..." -H 'Content-Type: application/json' \
  -d '{"model": "gpt-x", "stream": true, "messages": [{"role": "user", "content": "hello"}]}'
```

```bash
curl https://gateway.example.com/v1/messages \
  -H "x-api-key: sk-..." -H 'anthropic-version: 2023-06-01' -H 'Content-Type: application/json' \
  -d '{"model": "claude-x", "max_tokens": 256, "messages": [{"role": "user", "content": "hello"}]}'
```

### Images and audio

| Endpoint | Notes |
| --- | --- |
| `POST /v1/images/generations` | Text to image |
| `POST /v1/images/edits` | Multipart edit |
| `POST /v1/images/variations` | Multipart variation |
| `POST /v1/audio/speech` | Text to speech |
| `POST /v1/audio/transcriptions` | Multipart transcription |
| `POST /v1/audio/translations` | Multipart translation |

### Video

| Endpoint | Notes |
| --- | --- |
| `POST /v1/videos` | Create a video job |
| `GET /v1/videos/{video_id}` | Job status |
| `GET /v1/videos/{video_id}/content` | Download the result |
| `POST /v1/videos/{video_id}/remix` | Remix |
| `DELETE /v1/videos/{video_id}` | Delete |

Video jobs are routed only through a channel's OpenAI-protocol address. Every lookup checks that the key belongs to the caller.

### Discovery

`GET /v1/models` lists the models the key can call. `GET /v1/me` returns the key's quota, its limits, and the customer price of each callable model:

```json
{
  "name": "team-a", "key_prefix": "sk-abcd1234",
  "quota_total": 100.0, "quota_used": 4.2, "quota_remaining": 95.8,
  "tenant_quota_total": 1000.0, "tenant_quota_used": 420.0,
  "rpm_limit": 600, "tpm_limit": 200000,
  "models": ["gpt-x"],
  "model_prices": {"gpt-x": {"prompt": 3.0, "completion": 15.0, "cached": 0.3, "cache_write": 3.75, "request": 0}},
  "model_prices_source": "selling_price",
  "channel_ids": []
}
```

Prices are USD per 1M tokens; `request` is a per-call price. When several channels serve one model at different prices, the highest is shown and each call is billed at the channel that actually served it.

## Management API

### Sessions and accounts

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/login` | public | Password to JWT |
| `GET` | `/api/me` | any signed-in account | Current account, role, tenant |
| `PUT` | `/api/password` | session only | Change password; revokes older sessions and tokens |
| `GET` `POST` | `/api/tokens` | platform, session only | List and create management tokens |
| `DELETE` | `/api/tokens/{id}` | platform, session only | Revoke one |

### Tenants

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/tenants` | Page of tenants with key counts and limits |
| `GET` | `/api/tenants/all` | Every tenant, for selectors |
| `POST` | `/api/tenants` | Create tenant and its login. `{"username": "alpha"}`; `name` defaults to the username, the initial quota is 0, and a password is generated when omitted |
| `GET` | `/api/tenants/{id}` | One tenant |
| `PUT` | `/api/tenants/{id}` | Description, enabled flag, model range, key cap, shared limits, `model_budgets` |
| `PUT` | `/api/tenants/{id}/quota` | Set the cumulative cap; requires `operation_id` |
| `PUT` | `/api/tenants/{id}/password` | Reset to a temporary password and revoke old sessions |

```bash
# Provision, top up 50 USD, and hand out the first key, all as a script.
curl -s -X POST https://gateway.example.com/api/tenants \
  -H "Authorization: Bearer $FMK" -H 'Content-Type: application/json' \
  -d '{"username": "alpha", "quota_total": 0}'
```

```bash
curl -s -X PUT https://gateway.example.com/api/tenants/3/quota \
  -H "Authorization: Bearer $FMK" -H 'Content-Type: application/json' \
  -d "{\"quota_total\": \"50\", \"reason\": \"monthly top-up\", \"operation_id\": \"$(uuidgen)\"}"
```

`operation_id` makes a top-up idempotent: replaying the same id returns the recorded result instead of charging twice. Reusing an id for a different amount returns `409`. Before and after totals are always written to the management event log.

### Keys

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/keys` | Page of keys; tenants see only their own |
| `POST` | `/api/keys` | Create a key; plaintext returned once |
| `GET` `PUT` | `/api/keys/{id}` | Detail and update. A platform administrator may also set `model_budgets` |
| `DELETE` | `/api/keys/{id}` | Revoke (default) or delete with `?permanent=true` |
| `POST` | `/api/keys/{id}/reset` | Replace the secret; optional `grace_seconds` (0 to 7 days). Plaintext returned once |
| `GET` | `/api/keys/{id}/usage` | Last 50 requests of one key |
| `GET` | `/api/keys/summary` | Tenant totals (tenants only) |
| `GET` | `/api/keys/models` | Callable models at customer prices, optionally for one `key_id` |
| `GET` | `/api/keys/channels` | Channels a key may bind to, without upstream addresses |
| `GET` | `/api/keys/bill`, `/api/keys/bill.csv` | Per-key spend for a UTC date range |
| `GET` | `/api/keys/logs`, `/api/keys/logs.csv` | Request metadata across keys |

```bash
curl -s -X POST https://gateway.example.com/api/keys \
  -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' \
  -d '{"name": "team-a", "quota_total": 20, "concurrent_limit": 10}'
```

```json
{"id": 7, "name": "team-a", "key_prefix": "sk-abcd1234", "quota_total": "20.000000", "key": "sk-..."}
```

Revoking keeps the key in the list and keeps its spend. `DELETE /api/keys/7?permanent=true` removes the row once it has no unsettled requests (`409` otherwise); its requests, daily usage and spend history stay in bills and logs, and the tenant's used quota is not restored.

Tenant request logs (`/api/keys/logs`) return metadata only, in a fixed whitelist:

`request_id`, `client_request_id`, `created_at`, `api_key_id`, `api_key_name`, `model_requested`, `endpoint`, `is_stream`, `status_code`, `latency_ms`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `cached_tokens`, `cost`, `usage_source`, `error_origin`.

Filters: `key_id`, `model`, `result=success|error`, `start`, `end`, `request_id`, `client_request_id`, `before_id`, `page`, `size`. The CSV adds `key_prefix` and takes `lang=zh|en`.

### Channels, models and prices

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` `POST` | `/api/channels` | List and create upstream channels |
| `GET` `PUT` `DELETE` | `/api/channels/{id}` | One channel |
| `POST` | `/api/channels/{id}/test` | Connection test through both protocol entry points |
| `POST` | `/api/channels/{id}/fetch-models` | Pull the upstream model list |
| `POST` | `/api/channels/fetch-models-preview` | Same, before the channel exists |
| `POST` | `/api/channels/{id}/recover` | Re-enable a channel the breaker paused |
| `GET` | `/api/channels/health/status` | Health of every channel |
| `GET` `POST` | `/api/model-prices` | List and create model prices |
| `GET` `PUT` `DELETE` | `/api/model-prices/{id}` | One price |
| `GET` | `/api/model-prices/unpriced` | Models an enabled channel serves but nobody priced |
| `GET` | `/api/model-prices/export` | Every price, in the shape `POST /api/model-prices/bulk` accepts |
| `POST` | `/api/model-prices/bulk` | Create or update by model name; returns created, updated and skipped |
| `GET` `POST` | `/api/model-groups` | List and create customer-visible model groups |
| `GET` `PUT` `DELETE` | `/api/model-groups/{id}` | One group |
| `GET` `POST` | `/api/models` | Model catalogue with channels and probe summaries |
| `GET` `PUT` | `/api/models/check-settings` | Health, pelican and question check switches and intervals |
| `POST` | `/api/models/probe` | Run one check now |
| `GET` | `/api/models/probes` | Check history |
| `GET` | `/api/models/probes/{id}/artifact` | The SVG of one pelican run (platform only) |

A channel:

```bash
curl -s -X POST https://gateway.example.com/api/channels \
  -H "Authorization: Bearer $FMK" -H 'Content-Type: application/json' \
  -d '{
    "name": "vendor-a", "provider": "openai",
    "base_url": "https://api.vendor.example/v1",
    "other_base_url": "https://api.vendor.example/anthropic",
    "api_key": "<upstream-key>",
    "models": ["gpt-x"],
    "price_multiplier": 1.2,
    "price_overrides": {"gpt-x": {"prompt": 3.0, "completion": 15.0}},
    "priority": 10, "weight": 1
  }'
```

- `provider` is the channel's own protocol (`openai` or `anthropic`). `other_base_url` is the optional address of the same upstream account on the other protocol; keys, models, prices and health are shared.
- A fixed price in `price_overrides` wins; otherwise the customer price is the model price times `price_multiplier`. A disabled model price refuses the model even when a fixed price exists.
- Upstream secrets are encrypted and never returned; responses carry masked values only.

Prices are USD per 1M tokens: `prompt_price`, `completion_price`, `cached_price`, `cache_write_price`, plus `request_price` per call.

### Usage, logs, audit and settlements

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/stats/overview`, `usage`, `by-channel`, `by-key`, `by-model`, `by-tenant`, `cache`, `error-rate`, `latency`, `throughput`, `sessions`, `sessions/{id}` | platform | Dashboards and cost insight; `/api/insights` powers the per-session cache view |
| `GET` | `/api/logs` | platform | Request log list with filters |
| `GET` | `/api/logs.csv` | platform | Export; 31 days and 100,000 rows per file |
| `GET` | `/api/logs/{request_id}` | platform | One log entry |
| `GET` | `/api/logs/{request_id}/audit` | platform, session only | Stored request body and secret findings |
| `GET` | `/api/audit/keys`, `/api/audit/keys/{id}/requests`, `/api/audit/views` | platform, session only | Audit overview |
| `POST` | `/api/audit/review` | platform, session only | AI review of selected requests |
| `POST` | `/api/audit/keys/{id}/report-downloads` | platform, session only | Record a report download |
| `GET` | `/api/settlements` | platform | Unfinished settlements |
| `POST` | `/api/settlements/{id}/retry`, `/api/settlements/{id}/resolve` | platform | Retry or resolve a settlement |

```bash
curl -s -o logs.csv -H "Authorization: Bearer $FMK" \
  'https://gateway.example.com/api/logs.csv?tenant_id=3&start=2026-12-01T00:00:00Z&end=2026-12-08T00:00:00Z'
```

Exports default to the last 7 days, refuse more than 31 days or 100,000 matching rows with `422`, stream the result, start with a UTF-8 BOM, and escape cells that begin with `=`, `+`, `-` or `@`. Each export writes a `logs.export` management event.

### Settings and security

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` `PUT` | `/api/settings` | Log retention, health threshold and interval, sticky sessions, routing strategy, auto cache control |
| `GET` `PUT` | `/api/settings/alerts`, `POST /api/settings/alerts/test` | Alert webhooks |
| `GET` `POST` | `/api/settings/metrics-token`, `/api/settings/metrics-token/reset` | Prometheus scrape token (session only) |
| `GET` `PUT` | `/api/security` | Freeze, keyword filter, secret scan |
| `PUT` | `/api/security/ai-audit`, `/api/security/inference-audit`, `/api/security/secret-scan` | Individual switches |
| `GET` `POST` | `/api/security/keywords` | Keyword list and create |
| `PUT` `DELETE` | `/api/security/keywords/{id}` | One keyword |
| `GET` `POST` | `/api/users` | Platform administrator accounts (session only) |
| `PUT` `DELETE` | `/api/users/{id}` | One administrator (session only) |
| `PUT` | `/api/users/{id}/password` | Reset an administrator's password (session only) |

## Operations endpoints

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/livez` | `200` while the process is listening |
| `GET` | `/readyz`, `/healthz` | `200` only when MySQL and Redis both answer |
| `GET` | `/api/management-events` | Platform administrator password session; configuration changes |
| `GET` | `/metrics` | Prometheus; loopback without a token, elsewhere `Authorization: Bearer <metrics token>` |

## Versioning

The API is versioned with the product (`CHANGELOG.md` records every visible change, migration and compatibility break). `/v1/*` follows the OpenAI and Anthropic wire formats; the management API under `/api/*` may gain fields in a minor release but does not change existing ones without a note in the changelog.
