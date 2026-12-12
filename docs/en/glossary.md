# Glossary

One term per concept, in English and Chinese, so the documentation and the console read the same way. English pages use the left column; Chinese pages and the console use the right.

| English | 中文 | Meaning |
| --- | --- | --- |
| Platform administrator | 平台管理员 | The role that opens tenants, sets channels and prices, and handles exceptions. Two fixed roles exist, this one and tenant |
| Tenant | 租户 | A customer or an internal department. One login, one cumulative USD budget, its own keys |
| Tenant account | 租户账号 | The tenant's login. It cannot create accounts |
| Management token | 管理令牌 | `fmk_...`, a platform administrator's second login for scripts. Same permissions, no scopes, revocable |
| Session | 登录会话 | The short-lived JWT from `POST /api/login` |
| Inference key | 推理 Key | `sk-...`, used to call models on `/v1/*`. Never valid on the management API |
| Key prefix | Key 前缀 | The 8 visible characters of a key, stored alongside its hash |
| Channel | 渠道 | One upstream account: address(es), credentials, models, price multiplier, priority, health |
| Upstream | 上游 | The model provider the gateway forwards to |
| Provider | 供应商 / 协议 | The channel's own protocol, `openai` or `anthropic` |
| Other protocol URL | 另一协议地址 | Optional second address of the same upstream account on the other protocol |
| Native pass-through | 原生透传 | Requests are forwarded unchanged; no protocol translation |
| Model mapping | 模型映射 | The name the upstream knows a model by, when it differs from the customer-facing name |
| Model group | 模型分组 | A customer-visible set of models a key or tenant may use |
| Model price | 模型售价 | The platform's price per 1M input, cached, cache-write and output tokens, plus a per-request price |
| Price multiplier | 价格倍率 | Applied to the model price to get this channel's customer price |
| Price override | 固定价 | A fixed customer price set on one channel for one model |
| Selling price | 客户价 | What the tenant pays: the snapshot taken before dispatch |
| Quote snapshot | 报价快照 | The price fixed for one request before it is sent upstream |
| Usage source | 用量来源 | Where token counts came from: `upstream`, `estimated`, `mixed` or `legacy` |
| Cache read / cache write | 缓存读 / 缓存写 | Tokens served from or written to the provider's prompt cache, priced separately |
| Budget | 额度 | A cumulative USD cap on a tenant or a key. `-1` means unlimited |
| Window limit | 滚动限额 | An optional USD cap over a rolling 5-hour, 1-day or 7-day window |
| Admission | 准入 | The checks before dispatch: state, model, IP, RPM, TPM, budget, concurrency |
| Occupied | 占用 | Estimated spend held by requests whose outcome is unknown |
| Pending | 尚未入库 / 待入库 | Spend queued in Redis but not yet written to MySQL |
| Settlement | 结算 | The record of a charge that cannot use the fast path; states `pending`, `settled`, `failed`, `uncertain`, `released` |
| Uncertain | 结果未知 | The upstream may have run; the estimate stays held until reconciled |
| Circuit breaker | 熔断 | Pausing a channel after repeated failures |
| Failover | 故障切换 | Moving to another channel of the same model and protocol, before the first streamed byte |
| Health check | 健康检查 | One short real request per channel and model, on by default |
| Pelican check | 鹈鹕动图 | Degradation check asking for an animated SVG of a pelican on a bicycle; off by default |
| Question check | 题目测试 | Degradation check running 18 graded questions; off by default |
| Probe | 检测 | One run of a check, stored in `model_probes` |
| Request log | 请求日志 | Per-request metadata: ids, time, key, model, status, tokens, cost |
| Audit | 审计 | Storage and review of request bodies, secret findings and reports. Platform-only |
| Secret scan | 密钥扫描 | Finding and masking credentials in request bodies before storage |
| AI review | AI 审查 | A model-generated report over selected saved requests |
| Management event | 管理事件 | The audit trail of platform changes and body views |
| Token bucket (TPM) | 每分钟 Token | Tokens per minute, for a key and for its tenant |
| RPM | 每分钟请求 | Requests per minute, for a key and for its tenant |
| Concurrency | 并发 | Simultaneous in-flight requests, for a key and for its tenant |
| Platform-owned key | 平台自用 Key | A key belonging to the hidden internal tenant (`is_system`) |
| System tenant | 内部空间 | The hidden `is_system` tenant that owns platform keys |
| Revoke | 撤销 | Stop a key from authenticating; its spend history stays |
| Delete | 删除 | Remove a key row permanently; spend, logs and bills stay |
