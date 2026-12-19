# Quickstart

Get from a shell to a working first request in about five minutes.

## 1. Start the gateway

You need Docker and Docker Compose on the host.

```bash
git clone https://github.com/dromara/five-api.git && cd five-api
./service.sh deploy
```

This pulls `ghcr.io/dromara/five-api` and starts the gateway, MySQL and Redis. Data lives in `data/mysql` and `data/redis`; the gateway container is stateless and can be rebuilt at any time.

Building from source instead:

```bash
./service.sh install   # Python 3.12 virtualenv and npm packages
docker build -t ghcr.io/dromara/five-api:0.10.0 .
./service.sh deploy
```

Check it is up:

```bash
curl -s http://127.0.0.1:8080/healthz
```

`{"status": "ok"}` means MySQL and Redis are both reachable. Anything else, read `./service.sh logs`.

## 2. Sign in

Open `http://<server-ip>:8080` and log in as `admin` / `admin123`.

The first login force-changes the password. Use at least 12 characters mixing three of: upper case, lower case, digits, symbols. The old password and `admin123` are both refused.

## 3. Add a channel

**Channels → New channel.** A channel is one upstream account.

| Field | Example | Notes |
| --- | --- | --- |
| Name | `vendor-a` | Shown in the console only |
| Provider | `openai` | The channel's own protocol: `openai` or `anthropic` |
| Base URL | `https://api.vendor.example/v1` | The address of that protocol |
| Other protocol URL | `https://api.vendor.example/anthropic` | Optional: the same account on the other protocol |
| API key | `sk-upstream-...` | Encrypted at rest, never shown again |
| Models | `gpt-x` | What the upstream serves |

Use **Test connection** before saving: it calls both protocol entry points and reports each one. **Fetch models** pulls the upstream's model list if it publishes one.

A channel can serve OpenAI and Anthropic clients at once through one account. Add the second URL and the gateway routes each client to the matching address; it still passes requests through unchanged and never translates between protocols.

## 4. Set the price

**Pricing → Model prices → New.**

Prices are USD per 1M tokens; `request price` is a per-call charge. Only an explicit 0 makes a model free, and a model without a price is refused rather than billed at zero.

With a price multiplier on the channel (`1.2`, say), the customer pays the model price times the multiplier. A fixed price in the channel's price overrides takes precedence over both.

If you skip this step, calls to that model fail with a "no selling price" rejection. That is deliberate.

## 5. Open a tenant account

**Accounts → Tenants → New.** Only a username is required.

- `name` defaults to the username.
- The initial budget is `0`. Top it up afterwards (see below).
- Omit the password to have one generated and shown once. The tenant must change it at first login.
- The tenant gets its own console login and sees only its own keys, usage and bill.

Top up the budget:

```bash
curl -s -X PUT http://127.0.0.1:8080/api/tenants/3/quota \
  -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' \
  -d "{\"quota_total\": \"50\", \"reason\": \"first month\", \"operation_id\": \"$(uuidgen)\"}"
```

`operation_id` makes a top-up idempotent: replaying it does not charge twice.

Limits that apply to every key of the tenant: `rpm_limit`, `tpm_limit`, `concurrent_limit`, plus optional rolling 5-hour, 1-day and 7-day budgets. `-1` means unlimited. All keys share the tenant's budget.

## 6. Create a key

As the tenant (or as an administrator for the platform's own use), **API Keys → New**.

| Field | Meaning |
| --- | --- |
| Name | Free text, shown in logs and bills |
| Budget | `-1` unlimited, or a USD cap. Never a way to restore the tenant's budget |
| Allowed models | Restrict which models this key may call |
| Allowed IPs | Optional allowlist, CIDR accepted |
| Channels | Optional: only route through these channels |
| Expires at | Optional |

The plaintext `sk-...` is shown exactly once. Copy it now; only its hash is stored. If it leaks, revoke it and create a new one.

## 7. Make the first request

```bash
curl http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer sk-..." \
  -H 'Content-Type: application/json' \
  -d '{"model": "gpt-x", "max_tokens": 64,
       "messages": [{"role": "user", "content": "Hello"}]}'
```

Any OpenAI SDK works by pointing `base_url` at `http://<server-ip>:8080/v1`. For Claude Code and Anthropic SDKs use `ANTHROPIC_BASE_URL=http://<server-ip>:8080` and the same key.

## 8. Confirm it was billed

**Request logs** shows the request with its cost, tokens and latency. As the tenant, **API Keys → Request logs** shows the same metadata for that tenant's keys, and **Bill** shows spend per key for a date range, exportable as CSV.

If a request is rejected, check in this order: key budget used up, tenant budget used up, model not in the key's allowlist, no price for the model, IP not allowed, rate limit.

## Where next

- [API Reference](api.md) for every endpoint and credential.
- [Architecture](architecture.md) for what happens inside a request.
- [Operations](operations.md) for upgrades, secrets, backups and incident handling.
