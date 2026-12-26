# Architecture

Five API is a multi-tenant gateway in front of OpenAI, Anthropic, Gemini, DeepSeek, Qwen and other upstreams. It opens an account for each tenant with a USD budget, keeps every charge accounted for, and passes requests through without translating protocols.

## Roles and credentials

| Identity | Can do |
| --- | --- |
| Platform administrator | Create tenant accounts, set prices, channels, budgets, shared limits and the model range; manage platform configuration; disable or revoke a customer key; create keys for the platform's own use |
| Tenant account | Change its own password; create, restrict, disable and revoke its own keys; see its own usage and spend. It cannot create accounts |
| Inference key (`sk-`) | Call the models it is allowed to call. Nothing else |

- One login per tenant. A role and its `tenant_id` cannot change after creation; the only switch for a customer's business is `Tenant.is_enabled`.
- A platform administrator's own keys go to a hidden internal tenant (`is_system`) and never appear in customer lists. Administrators cannot create keys on a customer's behalf.
- Management sessions are short-lived JWTs (60 minutes by default, `JWT_EXPIRE_MINUTES`). The console keeps the JWT in an HttpOnly cookie; scripts can still send the token from the login response. Every request re-reads the role, active flag and `token_version` from the database, so extra claims in the token are ignored; a password change or reset invalidates older sessions.
- Management tokens (`fmk_`) are a second login for administrators, for scripts. They carry the account's permissions with no scopes, are revoked by a password change, a reset, disabling the account, a role change or a forced password change. Sensitive endpoints stay session-only (see [API Reference](api.md)).
- Inference keys store only a SHA-256 hash and an 8-character prefix. The plaintext appears once, in the creation or reset response, which is sent with `Cache-Control: no-store`. A reset keeps the key's quota and history; the previous secret can stay valid for up to 7 days.
- Upstream credentials are encrypted with `ENCRYPTION_KEY`; JWTs are signed with `SECRET_KEY`. The two are separate secrets and live outside the database.

## Request path

```
sk- key ─▶ key & tenant state, model, IP, RPM ─▶ candidate channels ─▶ price snapshot
        ─▶ TPM (key, then tenant) ─▶ budget admission ─▶ concurrency (key, then tenant)
        ─▶ upstream (native passthrough) ─▶ charge ─▶ background write
```

1. **Authenticate.** The key is looked up by hash. Disabled, revoked, expired or IP-blocked keys are rejected before anything else. The tenant's enabled flag is checked with the key.
2. **Authorize.** The requested model must be within the tenant's model range and the key's allowlist. A key bound to specific channels is routed only through those.
3. **Price.** The customer price is fixed as a snapshot before dispatch: a channel's fixed price if it defines one, otherwise the model price times the channel's multiplier. A model with no price is refused, not billed at zero; an explicit zero price is valid.
4. **Admit.** Key and tenant RPM, then TPM, then budget, then concurrency. Budget admission compares spend already written, spend queued in Redis and the amount held by requests whose outcome is unknown. There is no lock and no reservation, so concurrent requests can jointly cross the remaining balance; the excess is charged in full.
5. **Dispatch.** Channels for the same model are tried in priority order with failover. Only the model the client asked for is used; there is no fallback to a different model.
6. **Charge.** The charge and its request log commit together, exactly once.

If the queued spend cannot be read from Redis, the request returns `503 accounting_unavailable` and the upstream is never called. Refusing to serve unbilled is deliberate.

## Billing

There is one billing path, the same idea as LiteLLM's: admit first, write in batches.

- A charge is pushed onto `five:billing:queue` and a pending counter is incremented. Each worker moves a batch into its own processing list every 0.5 seconds, commits request logs, daily usage and the key's and tenant's `quota_used` in one transaction, then removes the batch and decrements the counter.
- A failed batch goes back to the queue. The list of a worker that died is returned to the queue by another worker, and a request id is written once, so nothing is charged twice.
- A few cases cannot use the queue: a price that went missing after dispatch, a failure to enqueue, or an internal call without a budget. They settle in a SQL transaction through a settlement record.
- An upstream outcome that is unknown — a stream that ended without its terminator, a worker killed mid-flight — writes an `uncertain` settlement and keeps an estimated amount held (the most expensive candidate channel for that request) until an operator resolves it.
- Lock order is always Tenant → APIKey → Settlement. A key's charge, the tenant's charge, the request log and daily usage commit together. A settlement failure never replays an upstream call that already happened.
- Missing usage is estimated and labelled `usage_source`; explicit zero usage is recorded as zero and kept apart from missing usage. Anthropic's `input_tokens` excludes cached tokens and is normalised to the OpenAI `prompt_tokens` basis before billing.
- Input, cached read, cache write and output are priced separately. Images, audio and video can carry a per-request price.
- Client disconnects are billed for what was forwarded. Upstream usage is never replayed.

## Tenants, budgets and limits

- A tenant's budget is a cumulative USD cap. New tenants start at 0 and it does not reset automatically; only the platform raises it, with an `operation_id` that makes retries idempotent.
- Every key shares the tenant's budget. A key's own cap is optional and never adds to the tenant's balance. Revoking or creating a key does not clear spend already recorded.
- New tenants get 120 RPM, 100,000 TPM and 10 concurrent requests by default, each adjustable to a positive number or `-1`. Rolling 5-hour, 1-day and 7-day USD caps are optional.
- A tenant can have 100 active keys by default; key creation is limited per tenant.
- A rejected request keeps its protocol's error shape. Business rejections use fixed codes so clients can tell them apart: `model_not_priced` (400), `quota_exceeded` / `tenant_quota_exceeded` / `window_limit` / `tenant_window_limit` / `model_budget_exceeded` / `tenant_model_budget_exceeded` (429), `duplicate_request` (409), `no_available_channel` (503). An exhausted budget never silently switches to a cheaper model.

## Channels and routing

A channel is one upstream account. It can carry two protocol entry points: its own (`provider`, `base_url`) and, optionally, the same account on the other protocol (`other_base_url`).

- Keys, models, model mapping, prices, priority, weight and health are shared between the two entry points, so a vendor that speaks both OpenAI and Anthropic needs one channel.
- Routing picks candidates by the protocol of the incoming request. The request is forwarded as it is; the gateway never translates between protocols.
- Failover happens only between channels of the same model and the same protocol, and only before the first streamed byte has been sent.
- Circuit breaking and health are per channel, not per protocol: an entry point failing repeatedly pauses the whole channel.
- Video jobs use the OpenAI-protocol entry point only.

## Request logs and boundaries

- Tenants see request metadata only, from a fixed whitelist: ids, timestamps, key name, model, endpoint, status, latency, token counts, cost, usage source and error origin. No channel, upstream status, upstream error text, model mapping, cost breakdown, audit flags, IP or session.
- Bodies, secret-scan findings, AI review and audit reports are platform-only. Request log and audit endpoints return `404` to tenants rather than hinting that a resource exists.
- An administrator reading a body or downloading a report writes a management event recording who, when, which key, and which requests.
- Upstream errors forwarded to tenants have the platform's upstream organisation, project id and limits removed; the administrator's log keeps the original.

## Model checks

Checks are synthetic regression signals, never proof of which model an upstream really serves, and a failing check never disables a channel automatically.

- **Health check**: one very short real text request, on by default every 900 seconds.
- **Pelican SVG check**: asks every text model the same single sentence, "draw an animated SVG of a pelican riding a bicycle", with no hints, and scores only whether the picture makes sense. Parts are found by shape and position in pure Python; logical errors cap the total score, so any of them fails the 70-point line.
- **Question check**: 18 randomised medium, hard and expert questions per run, generated and graded by program, modelled on IFEval, BIG-Bench Hard, GSM-Symbolic, CRUXEval and ZebraLogic. Passing line 60.

The two degradation checks are off by default and cost real upstream tokens whenever they run; each has its own switch and interval. A configuration without the current-generation marker treats both as off, so an upgrade never starts spending silently.

## Deployment shape

One gateway image plus MySQL 8 and Redis 7. On Compose the gateway runs Uvicorn with N workers (the container's CPU count, at most 8); on Kubernetes it runs one worker per replica (`RUN_MIGRATIONS=0`, migrations in a separate Job) and scales by replica count. The gateway is stateless: rebuild it at any time. All workers share one `SECRET_KEY`, one MySQL database and one Redis. Redis persistence (AOF, every second) is required: losing it loses charges that were queued but not yet written.
