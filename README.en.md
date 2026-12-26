<div align="center">

# Five API

### 📖 [Documentation dromara.org/five-api/en](https://dromara.org/five-api/en/) · [中文](https://dromara.org/five-api/)

**A lightweight, pass-through multi-tenant AI gateway: hand out budgets, rate limits and audit to others, and account for every charge**

<a href="README.md">简体中文</a> | <strong>English</strong>

[![CI](https://github.com/dromara/five-api/actions/workflows/ci.yml/badge.svg)](https://github.com/dromara/five-api/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/dromara/five-api?color=brightgreen)](https://github.com/dromara/five-api/releases/latest)
[![License](https://img.shields.io/github/license/dromara/five-api?color=brightgreen)](LICENSE)
[![Image](https://img.shields.io/badge/image-ghcr.io-blue)](https://github.com/dromara/five-api/pkgs/container/five-api)
[![Docs](https://img.shields.io/badge/docs-dromara.org%2Ffive--api-blue)](https://dromara.org/five-api/)

[User guide](docs/USER_GUIDE.md) · [Clients](docs/CLIENTS.md) · [Operations](docs/OPERATIONS.md) · [Benchmarks](docs/BENCHMARK.md) · [Changelog](CHANGELOG.md) (linked documents are in Chinese)

</div>

---

## About

Five API connects OpenAI, Claude, Gemini, DeepSeek, Qwen and other upstreams. The platform opens an account for each tenant with a USD budget; tenants manage their own keys, can spend only their own budget, and every charge is accounted for. MIT licensed with no enterprise edition, deployed with `./service.sh deploy`.

| Use case | Tenants are | Mainly used |
| --- | --- | --- |
| Reselling | Your customers | No unpriced requests, per-channel prices, per-request reconciliation; requests are refused when accounting is unavailable |
| Inside a company | Departments, teams or projects | Department budgets and chargeback, rate limits, request audit and leak investigation, degradation checks |

It is not a public relay: there is no self sign-up or online top-up, and accounts are opened by the platform. Nor does it aim to support the most providers; getting the money right comes first.

## Core features

| | Feature | What it means |
| --- | --- | --- |
| 🪶 | **Lightweight** | One image plus MySQL and Redis, up with a single `./service.sh deploy`, or an explicit Deployment in `deploy/k8s/` with external managed MySQL and Redis. The console is built in and there are only two fixed roles, platform administrator and tenant |
| 🔀 | **Native pass-through** | OpenAI and Anthropic requests are forwarded as they are, with no protocol translation, so `tool_use`, thinking, streaming and cache usage match the upstream. Claude Code and Codex connect by changing one URL |
| ⚡ | **Fast** | 47,000–53,000 requests per minute on one host, and only 6–19 ms slower than a direct call to first token on a real channel. Charges go to a Redis queue and are written in batches, with no lock on the request path |
| 💰 | **Budgets and rate limits** | Tenant and key budgets, RPM, TPM and concurrency limits, rolling 5-hour, 1-day and 7-day limits, and a monthly USD cap per model. A used-up budget refuses requests instead of switching to a cheaper model |
| 🛡️ | **Security and audit** | Request content saved per key and scanned for secrets, which are masked before storage; an AI review produces a report. Only platform administrators can read content and every read is recorded. The audit page also lists management events. IP allowlists, encrypted upstream keys, and management credentials kept apart from inference keys |
| 🏢 | **Multi-tenant** | The platform opens accounts and assigns budgets; tenants manage their own keys and usage. Every query is scoped on the server. Keys can be bound to chosen channels, the same model can have a different price per channel, and billing follows the channel that actually served the request |

And the floor under all of it: **every charge adds up**. Charges and logs commit in one transaction and are deduplicated by request ID; 320 streamed requests through a real DeepSeek channel were recomputed one by one with **0 mismatches**.

![Dashboard](docs/images/dashboard.png)

<table>
  <tr>
    <td width="50%"><img src="docs/images/tenants.png" alt="Accounts"><br><sub><b>Multi-tenant</b>: accounts, budgets, shared limits</sub></td>
    <td width="50%"><img src="docs/images/keys.png" alt="Tenant usage"><br><sub><b>Tenant self-service</b>: own keys, usage and bill</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/audit.png" alt="Audit"><br><sub><b>Audit</b>: secret scan, masked fingerprints, AI review report</sub></td>
    <td><img src="docs/images/insights.png" alt="Cost insights"><br><sub><b>Cost insights</b>: cache hits and savings</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/channels.png" alt="Channels"><br><sub><b>Channel routing</b>: multiple channels, health, per-channel pricing</sub></td>
    <td><img src="docs/images/dark.png" alt="Dark theme"><br><sub><b>Dark theme</b>: one click at the top right</sub></td>
  </tr>
</table>

The console has a light and a dark theme and Chinese and English; switch both at the top right.

## Why the money does not leak

Whether you bill customers or charge back departments, the costly failures are budgets overspent, calls never billed and calls billed twice.

- **Admit first, write in batches, like LiteLLM.** A request is admitted when spend already written, spend still queued in Redis and the amount held by requests with an unknown outcome are below the key and tenant budgets, with no lock and no reservation. Charges go to a Redis queue and each worker writes them to MySQL in batches every 0.5 seconds. Requests running at the same moment can jointly spend past a balance; the excess is still charged.
- **No accounting, no request.** If the queued spend cannot be read from Redis, the request gets 503 `accounting_unavailable` and the upstream is never called.
- **No price, no request.** A model without a selling price is rejected instead of billed at zero. Only an explicit zero price makes it free.
- **The price is fixed before dispatch**, so changing prices mid-request does not affect it.
- **Charges and logs commit together.** Key debit, tenant debit, request log and daily usage commit in one transaction. A batch that fails or belongs to an exited worker is requeued and deduplicated by request ID, so it is charged exactly once. Requests with an unknown upstream outcome keep holding their estimate until reviewed.
- **Disconnected streams are billed** for what was forwarded. Missing upstream usage is estimated from the content, and the log records the usage source.
- **Retries are not charged twice.** An inference call may send `Idempotency-Key`. If the same key retries with the same value while the first call is still running or has already finished, the gateway returns 409 `duplicate_request` and does not charge again.

Spend past a balance under concurrency is still charged in full, never under-billed, so a balance can go slightly negative; new requests are refused once it is used up.

<details>
<summary><b>Verify it yourself</b>: each guarantee has automated tests that CI runs on every push</summary>

| Guarantee | Tests |
| --- | --- |
| Queued spend counts against the balance; failed or orphaned batches are charged exactly once | `tests/test_fast_billing.py` |
| Workers sharing a budget charge every admitted request exactly once | `test_two_workers_charge_every_admitted_request_exactly_once` |
| Unavailable accounting refuses the request before the upstream call | `test_redis_down_refuses_before_the_upstream_call` |
| Unpriced models are refused, never billed at zero | `test_unpriced_model_does_not_reach_upstream`, `test_selling_quote_never_silently_prices_at_zero` |
| Prices are fixed before dispatch | `test_selling_price_is_snapshotted_before_the_upstream_call` |
| Failed accounting recovers exactly once; unknown outcomes keep their hold | `test_accounting_rolls_back_and_recovers_exactly_once`, `test_unknown_outcome_holds_its_estimate_until_resolved` |
| Broken streams are billed and never replayed upstream | `test_real_http_stream_and_client_cancellation_releases_leases`, `test_disconnect_after_first_byte_does_not_replay_upstream` |

```bash
cd backend && ../.venv/bin/pytest -q tests/test_billing_invariants.py tests/test_billing_reliability.py tests/test_fast_billing.py
```

The benchmarks recompute every charge from the logged tokens and the price and reconcile it with the charge, key usage and tenant usage. All 8 simulated rounds pass, and 320 requests through a real DeepSeek channel show 0 mismatches. Raw data and commands are in the [benchmark report](docs/BENCHMARK.md).

</details>

## Compared with new-api and LiteLLM

| | Five API | [new-api](https://github.com/QuantumNous/new-api) | [LiteLLM](https://github.com/BerriAI/litellm) |
|---|---|---|---|
| Focus | Provisioned accounts, billing per customer or department | Public relay with self sign-up and online top-up | Internal enterprise egress, 100+ providers |
| Reservation | None, admitted on written plus queued spend; refused when Redis accounting is unreadable | Only estimated input reserved; skipped when the balance exceeds 10 USD | Relies on Redis; hard limits need fail-closed enabled separately |
| Unpriced model | Request refused | Price error returned | Allowed and billed at 0 |
| Same-host throughput (defaults, [measured](docs/BENCHMARK.md)) | 47,000–53,000 requests per minute | 43,000–45,000 | 28,000 |
| Request audit | Saved per key, secret scanning, AI review report | Request content not stored; viewing prompts is [not planned](https://github.com/QuantumNous/new-api/issues/7609) | Prompt logging optional; secret detection is [enterprise](https://docs.litellm.ai/docs/enterprise) |
| Tenant-managed keys, IP allowlists | Included under MIT | Supported | Team admins and IP allowlists are enterprise |
| Model quality checks | Health checks, a pelican drawing and a question test (degradation checks, off by default) | Connectivity and latency | Connectivity |
| Redis | Billing, rate limits and health all depend on Redis. If Redis cannot be read, new billed requests are refused. There is no second store | Depends on Redis | Depends on Redis |

Based on public documentation and issues as of October 2026. For new-api's reservation see `trust_quota_usd`; for LiteLLM budgets see the [docs](https://docs.litellm.ai/docs/proxy/users) and zero-cost billing of unpriced models in [cost tracking](https://docs.litellm.ai/docs/proxy/cost_tracking).

**When to choose something else**: for self sign-up, online payment or redeem codes, use new-api. For Bedrock, Vertex and many other providers or protocol translation, use LiteLLM. Dynamic roles, SSO and Helm packaging are not supported by Five API yet (use the plain YAML in `deploy/k8s/` with external managed MySQL and Redis for multiple replicas).

## Capabilities

| Area | What it does |
| --- | --- |
| Billing | Input, cache read, cache write and output priced separately; images, audio and video per call. Each channel can price the same model differently (selling price × channel multiplier, or a fixed price), billed at the channel that served the request. Prices can be exported as JSON and written back in bulk by model name |
| Tenants | Two fixed roles, platform administrator and tenant. Tenants manage their own keys, IP allowlists, RPM/TPM/concurrency and budgets; the platform can also set a monthly USD cap per model on a key or a tenant. Every query is scoped on the server |
| Routing | Priority tiers, then weight, least in-flight or lowest latency; multi-key pools, sticky sessions. Failover moves between channels of the same model and never swaps in a different model; keys can be bound to chosen channels. The channel list can be searched, filtered and enabled or disabled in bulk |
| Failover | 5xx, timeouts, 429 and revoked upstream keys switch channels; streams switch only before the first byte; circuit breaker, then a gradual recovery after consecutive successes; non-idempotent requests such as images and videos are never resubmitted |
| Audit | Request excerpts saved per key and scanned for private keys and AWS, GitHub and Slack tokens, which are masked before storage; excerpts are encrypted at rest. A cheap model can review a key's requests and produce a downloadable report. Management events record configuration changes and body views |
| Model quality | Availability checks (on by default), plus two degradation checks that are **off by default** because each run spends real upstream tokens: a pelican-on-a-bicycle animated SVG (every model gets the same one plain sentence, no hints) scored on whether the picture makes sense, where a logic failure such as a missing wheel, a bird not on the bike or parts that fly off while it animates caps the score,  and an 18-question test with no easy questions, modelled on IFEval, BIG-Bench Hard, GSM-Symbolic, CRUXEval and ZebraLogic, graded by code. Each has its own switch and schedule, every run records its token usage and an estimated cost, and all of it is a regression signal that never disables a channel |
| Cost | Daily cache hit and savings insights; automatic Anthropic cache markers; a used-up budget refuses requests instead of switching to a cheaper model |
| Security | Upstream keys encrypted at rest with an optional master key kept apart from the JWT key and outside the database; API keys shown once, and a key can be rotated in place with a grace period of up to 7 days. Alerts can go to Slack or email, and keys expiring within 7 days are summarized once a day |
| Console | Vue 3, Chinese and English. The console keeps the session in an HttpOnly cookie; scripts can still use the JWT from login. Request logs record the upstream request ID and first-token latency, and can be filtered by channel |

### Endpoints

Requests pass through natively without protocol translation, so usage matches the upstream.

| Type | Endpoints |
| --- | --- |
| OpenAI Chat / Responses | `POST /v1/chat/completions`, `POST /v1/responses` |
| Anthropic Messages | `POST /v1/messages`, `POST /v1/messages/count_tokens` |
| Embeddings / rerank | `POST /v1/embeddings`, `POST /v1/rerank` |
| Images / audio | `/v1/images/*`, `/v1/audio/speech`, `/v1/audio/transcriptions`, `/v1/audio/translations` |
| Video | `/v1/videos` create, query, download, delete, remix; tasks isolated per tenant |
| Models | `GET /v1/models`, returning only the models this key can use |

## Screenshots

| Cost insights | Model hub |
|---|---|
| ![Cost insights](docs/images/insights.png) | ![Model hub](docs/images/models.png) |
| **Channels** | **Tenants** |
| ![Channels](docs/images/channels.png) | ![Tenants](docs/images/tenants.png) |
| **Request logs** | **Audit report** |
| ![Request logs](docs/images/logs.png) | ![Audit](docs/images/audit.png) |
| **Model quality** | **Dark mode** |
| ![Model quality](docs/images/quality.png) | ![Dark mode](docs/images/dark.png) |

## Quick start

### Deploy

Requires Docker and Docker Compose; the image supports amd64 and arm64:

```bash
git clone https://github.com/dromara/five-api.git && cd five-api
./service.sh deploy   # pulls ghcr.io/dromara/five-api and starts the gateway, MySQL and Redis
```

Open `http://SERVER_IP:8080` and sign in as `admin` / `admin123`; a password change is required on first login, and the new password needs at least 12 characters mixing three of lowercase, uppercase, digits and symbols. Switch the console to English with the 中文 / EN toggle on the login page or in the header.

### First request

1. Add an upstream under Channels with its key and models, then test it.
2. Set a price under Selling Prices. Models without a price are refused.
3. Open a tenant under Tenant accounts with a budget. The tenant signs in and creates a key under API Keys; it is shown once.
4. Point clients at the gateway: `http://SERVER_IP:8080/v1` for OpenAI protocol, `http://SERVER_IP:8080` for Anthropic protocol.

List the models the key can use, then send a request:

```bash
export FIVE_API_KEY=sk-...
curl http://localhost:8080/v1/models -H "Authorization: Bearer $FIVE_API_KEY"
curl http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $FIVE_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-flash","max_tokens":64,"messages":[{"role":"user","content":"Hello"}]}'
```

### Claude Code and Codex

**Claude Code** (tested with 2.1.332) needs an Anthropic-protocol channel. In `~/.claude/settings.json`, using the gateway root without `/v1`:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://ai.example.com",
    "ANTHROPIC_AUTH_TOKEN": "sk-...",
    "ANTHROPIC_MODEL": "deepseek-v4-flash",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-v4-flash"
  }
}
```

**Codex CLI** (tested with 0.164.0) only speaks the Responses API, so the channel's upstream must support `/v1/responses`. In `~/.codex/config.toml`, then `export FIVE_API_KEY=sk-...`:

```toml
model = "deepseek-v4-flash"
model_provider = "five"

[model_providers.five]
name = "Five API"
base_url = "https://ai.example.com/v1"
env_key = "FIVE_API_KEY"
wire_api = "responses"
```

**Cursor** calls a custom base URL from Cursor's servers, so the gateway needs a public HTTPS address. Checked again on 2026-11-16: Agent CLI 2026.11.13 talks only to Cursor's own API and cannot stand in for that setting, and this environment has no public HTTPS gateway, so it is still untested. See the [client guide](docs/CLIENTS.md).

## Deployment and operations

All settings are written directly in `docker-compose.yml`; run `./service.sh deploy` again after changing them:

| Setting | Purpose |
| --- | --- |
| `MYSQL_PASSWORD` and other database passwords | Change before production; keep gateway and mysql in sync |
| `INIT_ADMIN_USERNAME`, `INIT_ADMIN_PASSWORD` | Create the first administrator only when none exists |
| `SECRET_KEY` | Login token key; without it logins end on every restart |
| `ENCRYPTION_KEY` | Upstream key encryption; without it a built-in public key is used. Migrate before setting it once channels exist |
| `WORKERS` | Worker processes, default one per CPU core, up to 8 |
| `ports` | 8080 by default |
| `API_DOCS` | `/docs`, `/redoc` and `/openapi.json` stay off unless this is `true` |

Use `/livez` for liveness (the process is listening). `/readyz` and `/healthz` check MySQL and Redis and belong on readiness. JSON bodies default to 32 MB.

### Kubernetes

`deploy/k8s/` has plain `kubectl apply` YAML: the gateway Deployment (`WORKERS=1`, scale by replicas), Service, Ingress, a one-shot migration Job, and ConfigMap/Secret examples. By default MySQL 8 and Redis 7 are external (Redis must persist), not deployed in the namespace; migrations run once and replicas start with `RUN_MIGRATIONS=0`, with `SECRET_KEY` and `ENCRYPTION_KEY` shared through a Secret. See [deploy/k8s/README.md](deploy/k8s/README.md).

For production:

- Put an HTTPS reverse proxy in front with response buffering off and a read timeout of at least 600 seconds, and list the proxy in `FORWARDED_ALLOW_IPS`; otherwise forged source addresses can bypass IP allowlists.
- Back up the database and the encryption key separately. With your own `ENCRYPTION_KEY`, a database backup alone cannot decrypt channel keys.
- To upgrade, change the image version in `docker-compose.yml` and deploy again; **read the [operations guide](docs/OPERATIONS.md) before upgrading from an older release**, since migrations may be required.

## Performance

On one 8-core, 16 GB machine, with every charge reconciled in each run:

| Test | Result |
|---|---|
| Simulated upstream capacity | About 60,000 requests per minute (4–8 workers), a single tenant included; 35,000–47,000 sustained once background writes are counted |
| Same-host comparison, background writes included | Five API 47,000–53,000 requests per minute, new-api 43,000–45,000, LiteLLM 28,000; p50 latency about 50, 85 and 115 ms |
| Real DeepSeek channel, 10–50 concurrent streams | All succeeded; first token only 6–19 ms slower than calling DeepSeek directly |

Full data is in the [benchmark report](docs/BENCHMARK.md).

## Limits

- No online payment, SSO, organization hierarchy or custom roles.
- Claude Code and Codex are tested only at the versions listed above; Cursor is untested.
- Degradation checks are regression signals and cannot prove which model an upstream serves; their upstream cost is paid by the platform.
- Billing follows the usage reported by the upstream, which may differ from the vendor's invoice. Also set budget alerts in your upstream accounts.

## Development

Backend FastAPI and Tortoise ORM, frontend Vue 3 and Element Plus. Requires Python 3.12 and Node.js 20.19+; only MySQL and Redis run in containers during development:

```bash
./service.sh install   # dependencies, Aliyun and npmmirror mirrors by default
./service.sh start     # backend :5002, frontend :5001
cd backend && ../.venv/bin/pytest -q
```

| Directory | Responsibility |
| --- | --- |
| `backend/app/routers/` | Management API and OpenAI/Anthropic inference endpoints |
| `backend/app/services/` | Billing queue and settlement, routing, rate limits, audit |
| `backend/app/providers/` | Upstream adapters |
| `backend/tests/` | Fast tests and integration tests against real MySQL and Redis |
| `backend/scripts/` | Benchmarks, release checks, smoke tests |
| `frontend/src/` | Admin console |

See the [contribution guide](CONTRIBUTING.md) for test setup, dependencies and migrations.

## Docs and community

| Resource | Link |
| --- | --- |
| Documentation | [Docs site](https://dromara.org/five-api/) · [API reference](https://dromara.org/five-api/en/api) |
| Docs (Chinese source) | [User guide](docs/USER_GUIDE.md) · [Clients](docs/CLIENTS.md) · [Operations](docs/OPERATIONS.md) · [Design](docs/DESIGN.md) · [Benchmarks](docs/BENCHMARK.md) |
| Plans | [Changelog](CHANGELOG.md) |
| Questions and ideas | [Issues](https://github.com/dromara/five-api/issues) |
| Bugs and feature requests | [GitHub Issues](https://github.com/dromara/five-api/issues); newcomers can start with [good first issue](https://github.com/dromara/five-api/labels/good%20first%20issue) |
| Security | Do not open public issues or attach keys, prompts or database contents; open a non-sensitive issue to request a private channel |

Include the version, deployment method, reproduction steps and redacted logs when reporting problems.

## Disclaimer

> [!WARNING]
> - This project is intended only for lawfully authorized AI API management, internal budget allocation, usage tracking and cost accounting. Do not use it for anything that violates laws, regulations or upstream terms of service.
> - You must obtain upstream API keys, accounts and access lawfully and follow the upstream terms of service. You bear any account suspension, charges or other losses caused by violating them.
> - If you offer generative AI services or resell APIs to the public, you are responsible for the registration, licensing, content safety, identity verification, log retention, tax and upstream authorization duties required where you operate.
> - Request audit stores request content. Inform employees and comply with personal data protection laws before using it inside an organization, and handle customer data lawfully when serving others.
> - Billing, usage and degradation-check data are for reference only. They may differ from vendor invoices and the models actually served, and are not financial, legal or compliance advice. Rely on vendor invoices and set budget alerts in your upstream accounts.
> - The software is provided "as is" under the MIT License, without warranty of any kind. The authors and contributors are not liable for any direct or indirect loss arising from its use, including but not limited to financial loss, data loss, service interruption and third-party claims.
> - This project is not affiliated with OpenAI, Anthropic, Google, DeepSeek, Alibaba Cloud or any other vendor. Product names and trademarks belong to their respective owners.
>
> By using this project you confirm that you have read and agree to the above.

## License

[MIT](LICENSE), free for commercial use.
