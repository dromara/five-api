# Operations

Deployment, upgrades, secrets, backups and incident handling. The authoritative reference is [`docs/OPERATIONS.md`](https://github.com/dromara/five-api/blob/main/docs/OPERATIONS.md) in Chinese; this page covers the same ground for operators.

## Deployment

Production uses the root `Dockerfile` and Compose file.

```bash
./service.sh deploy     # pull the published image and start gateway, MySQL, Redis
./service.sh status     # containers and health
./service.sh logs       # gateway logs
./service.sh stop
```

- The gateway listens on `8080`; MySQL and Redis bind to loopback only.
- Data lives in `data/mysql` and `data/redis`. The gateway container is stateless and can be rebuilt at any time.
- `docker-compose.yml` pins the image tag; change the tag and run `deploy` to upgrade. If ghcr.io is slow to reach, `docker build -t ghcr.io/dromara/five-api:<version> .` builds the same tag locally and `deploy` uses it.
- `/livez` only says the process is listening; the image probe and Kubernetes liveness use it. `/readyz` and `/healthz` check MySQL and Redis and belong on readiness. Do not use `/healthz` as a liveness probe, or a dependency blip restarts the container.

Development is different: `./service.sh start` runs Uvicorn on `:5002` and Vite on `:5001` and starts only the MySQL and Redis containers. Never switch day-to-day development to the gateway container.

### Workers

The image runs `uvicorn --workers N`, N being the container's CPU count up to 8; set `WORKERS` in the Compose gateway environment to change it. On Kubernetes, prefer `WORKERS: 1` with more replicas.

- Charges queue in Redis (`five:billing:queue`); each worker writes a batch of up to 500 every 0.5 seconds. Pending spend (`five:billing:pending:*`) and held estimates (`five:billing:held:*`) count against budgets at admission.
- A batch being written lives in the worker's own `five:billing:processing:<id>`; if a worker dies, another returns it to the queue and rows already written are skipped by request id.
- Each worker writes a heartbeat to `five:process:<id>` (`PROCESS_STALE_SECONDS`, 60 by default).
- Scheduled work (settlement recovery, quota reset, log cleanup, model checks) is claimed with `SET NX`, so one worker runs each cycle.
- **Redis persistence is mandatory.** Compose enables AOF with an fsync every second. Losing Redis loses queued charges, video jobs and rolling-window state.
- All workers must share one `SECRET_KEY`; if it is not configured the entrypoint generates one per start and passes it to every worker, so a container restart logs everyone out.
- Each worker has its own MySQL pool, `200 / WORKERS` by default (clamped to 10–50), configurable with `MYSQL_POOL_SIZE`. Size MySQL's `max_connections` accordingly.
- `/metrics` aggregates all workers (`PROMETHEUS_MULTIPROC_DIR` is set in the image).

### Kubernetes

The YAML under `deploy/k8s/` applies with plain `kubectl apply` (no kustomize or Helm): namespace, ConfigMap for external MySQL and ingress settings, a Secret schema example, a one-shot migration Job, a multi-replica gateway Deployment (`WORKERS=1`, `RUN_MIGRATIONS=0`), Service and Ingress. MySQL 8 and Redis 7 are external managed services by default (Redis must enable AOF persistence), not deployed alongside the gateway. All pods share one `SECRET_KEY` and `ENCRYPTION_KEY` through a Secret; `FORWARDED_ALLOW_IPS` must be the ingress controller source range, never `*`. Upgrade by updating the image tag on the Job and Deployment, rerunning the Job, then rolling the Deployment. See `deploy/k8s/README.md`.

## Secrets

| Setting | Purpose |
| --- | --- |
| `SECRET_KEY` | Signs management JWTs |
| `ENCRYPTION_KEY` | Encrypts channel keys, alert URLs and signing secrets |
| `SECRETS_FILE` | JSON file holding `jwt_secret` and `encryption_key` |

Local development generates `data/secrets.json` on first run when neither is set. If ciphertext already exists, a missing or wrong key refuses to start; never delete and regenerate it.

The published image ships with `SECRETS_FILE` empty and reads no secret file, so both keys are optional, the same default posture as new-api:

- **No `SECRET_KEY`**: a random one per start; everyone logs in again after a restart.
- **No `ENCRYPTION_KEY`**: upstream keys are encrypted with a built-in public key, so a database leak is an upstream-key leak.
- **Recommended**: put two different random values of at least 32 characters into the Compose gateway environment and keep them apart from the database.

If you already stored channels with the built-in key, set `ENCRYPTION_KEY` and re-encrypt before starting:

```bash
docker compose run --rm --no-deps gateway python -m app.migrate_secrets --from-default
```

Upgrading from a very old Compose that kept secrets in a `gateway_secrets` volume: export `/var/lib/five-api/secrets.json` from the running old gateway and put its `jwt_secret` and `encryption_key` into the new `SECRET_KEY` and `ENCRYPTION_KEY`.

### Upgrading from the legacy database-stored key

1. Stop the old gateway and keep the database plus the old secret.
2. Run `aerich upgrade` with the new code.
3. Run `python -m app.migrate_secrets` (`docker compose run --rm --no-deps gateway python -m app.migrate_secrets` in containers).
4. The migration writes the external secret file, re-encrypts channels and alerts in one transaction and removes the old root key. If it fails, keep the file, fix the cause and rerun; do not switch to a different file.
5. Start, then verify login, channel decryption, two tenants, key creation, inference and charges.

## Backups and restore

Keep the database and the secret file apart, in separate protected locations. With your own `ENCRYPTION_KEY`, a database backup alone cannot decrypt channel keys; with the built-in key, treat the database as if it contained upstream keys.

With the gateway stopped:

```bash
umask 077
docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysqldump -u "$MYSQL_USER" --no-tablespaces --single-transaction "$MYSQL_DATABASE"' > mysql.sql
cp .env five-api.env
```

Encrypt and store both files separately. Redis holds queued charges, held estimates, video jobs and rolling-window data; let the queue drain before backing up and keep the Redis data directory too. Losing Redis does not damage spend already committed to SQL.

To restore, keep the gateway stopped, import the SQL into the chosen database, put the matching `.env` back with mode `0600`, then run migrations of the matching version and start. For incompatible schema changes, restore the whole matching version's data and secrets; do not roll back only the image.

## Log retention

`LOG_RETENTION_DAYS` defaults to 90; `0` disables cleanup. Cleanup runs on a schedule in the background. Setup replies on the schedule regardless, so a short retention is also the horizon for request-log search, sessions, exports and tenant log search.

## Settlement exceptions

The background keeps settling and retrying; there is no separate recovery page. **Settings** shows the exception entry only while `failed` or `uncertain` records exist.

| State | Meaning |
| --- | --- |
| `reserved` | A pre-upgrade reservation; no longer produced |
| `pending` | Actual usage saved when the charge could not be queued; retried with backoff |
| `settled` | Key, tenant, log and daily usage committed together; replaying it charges nothing |
| `failed` | Retries exhausted, or pricing failed; keeps its held amount until handled |
| `uncertain` | The upstream may have run but there is no trustworthy result; keeps an estimated held amount (also in `five:billing:held:*`) |
| `released` | Confirmed releasable; never rewrites spend already recorded |

For a known actual cost, use retry. For an unknown outcome, reconcile with the upstream and then release with a reason or charge the saved estimate. Platform endpoints: `POST /api/settlements/{id}/retry` and `/resolve`. A fault window exists between the upstream call and the local write, so exactly-once cannot be promised for the upstream side.

Watch `five_settlements_waiting{state="failed"}` and `state="uncertain"`; `five_settlement_retries_total` counts retries.

## Model checks

**Model quality → check settings** controls the scheduled checks platform-wide.

| Check | Default | Interval |
| --- | --- | --- |
| Health (`kind=health`) | On | 900 seconds |
| Pelican SVG (`kind=svg`) | **Off** | 30 minutes – 7 days |
| Question set (`kind=capability`) | **Off** | 30 minutes – 7 days |

The two degradation checks spend real upstream tokens: every run sends a request to every text model of every enabled channel. Measured on DeepSeek V4 with thinking disabled, the pelican run is about 2,000 output tokens and 6–20 seconds, roughly $0.002 (flash) to $0.008 (pro); the question run is about 10,000 input and 6,000–9,000 output tokens, roughly $0.012 to $0.04. Running everything hourly across six channel models can reach tens of dollars a day. The settings page shows the last 24 hours of estimated spend and a daily projection at the last run's cost.

**After upgrading**, a configuration without the current marker treats both degradation checks as off regardless of the old switch, so money is not spent silently. Save the check settings once to apply your choice. Migration 25–27 add `model_probes.artifact` (the SVG, last 24 per channel model), `usage` and `cost`; a downgrade drops them.

Checks never disable a channel and never prove a model's identity. Probe cost is the platform's; it is not charged to tenants. Records live in `model_probes` and tenants cannot read them.

## Sessions, limits and alerts

- The console keeps the session in the HttpOnly cookie `five_session`. Scripts can still use the JWT returned by login. Cookie writes must send `X-Five-Console: 1`, or the gateway returns 403. `POST /api/logout` clears the cookie.
- `/docs`, `/redoc` and `/openapi.json` stay off unless `API_DOCS=true`.
- JSON bodies default to 32 MB (`BODY_MAX_JSON_MB`) and uploads to 100 MB (`BODY_MAX_UPLOAD_MB`). A larger body returns 413.
- An inference call may send `Idempotency-Key`. A retry with the same key while the first call is running or already finished returns 409 `duplicate_request` and `x-should-retry: false`, and is not charged again.
- Keys and tenants may set `model_budgets`, a map of model name to this month's USD cap.
- `POST /api/keys/{id}/reset` replaces the secret and keeps quota and history. `grace_seconds` is 0 to 7 days.
- Alerts can also go to a Slack incoming webhook or to email. Email recipients are comma-separated. Sending needs `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM`. Keys expiring within 7 days are summarized once a day.
- The Audit page has a Management events tab. `GET /api/management-events` accepts only a platform administrator password session.

## Upgrades

The container runs migrations at startup, so an upgrade needs a short write pause. For a large table, add a nullable column or a new table first, keep both versions working, backfill, and drop the old column last. New indexes on a large table use `ALGORITHM=INPLACE, LOCK=NONE`.

Migration 31 makes `request_logs.request_id` unique. Rows that already share an id keep their cost and are renamed to `dup-<row id>`. It also adds model budgets, `first_token_ms`, `upstream_request_id` and the `usage_daily (tenant_id, day)` index.

Redis is required for billing, rate limits, concurrency and health. If queued spend cannot be read, the request returns 503. A single Redis outage stops new billed requests; the gateway does not keep a second ledger.

## Management tokens

Create and revoke under **Settings → API tokens**; at most 20 active tokens per administrator.

- **Rotate**: create the new token, deploy it to the script, confirm the old token's "last used" stops moving, then revoke it.
- **Leak**: revoke immediately. Changing the account's password or disabling it invalidates every token of that account at once.
- `token.create` and `token.revoke` management events record name and prefix; any write made by a token carries `token_prefix`.

## Log export

Tenant export (`/api/keys/logs.csv`) and platform export (`/api/logs.csv`) stream their output, so memory does not grow with row count. More than 31 days or 100,000 rows returns `422`. Exports are bounded by `LOG_RETENTION_DAYS`; older rows are already gone. Each export writes a `logs.export` management event with the range and row count.

## Network and proxies

Put only controlled sources in `FORWARDED_ALLOW_IPS`; never `*`, or clients can spoof their address and bypass key IP allowlists. Behind Compose, the proxy's source is the Compose network gateway (`docker network inspect five-api_default`), not `127.0.0.1`.

Public upstreams must use HTTPS by default; loopback, private networks and internal DNS may use HTTP for vLLM and similar. `ALLOW_INSECURE_UPSTREAMS=true` is an explicit exception for development. Upstream URLs do not accept credentials or query strings; put credentials in the channel key field.

The proxy must disable response buffering and allow a read timeout of at least 600 seconds for streaming.

## Incident handling

| Leaked | Action |
| --- | --- |
| Inference key (`sk-`) | Revoke it, create a new key, update the application's configuration. A new key does not restore spend already used |
| Account password | Reset it from the account page; the old JWT is revoked and the next login must change the temporary password. Deliver the temporary password privately |
| Management token (`fmk_`) | Revoke it; rotating the account password invalidates all its tokens |
| Upstream key | Revoke it at the vendor and update the channel |
| `SECRET_KEY` / `ENCRYPTION_KEY` | Plan re-encryption and session invalidation manually; there is no automatic rotation service |

Find a request with the `X-Request-ID` response header. Client-supplied request ids are recorded separately and are never used as a settlement idempotency key. Logs distinguish `upstream`, `estimated`, `mixed` and `legacy` usage sources. A missing price, an authentication dependency or a failed budget check never defaults to letting the request through.

Watch disk. MySQL keeps 30 days of binlogs by default and they grow quickly under load; a full disk stops both MySQL and Redis from writing and requests and settlements stall. Monitor it, and prune with `PURGE BINARY LOGS BEFORE NOW() - INTERVAL 3 DAY` when space is tight.
