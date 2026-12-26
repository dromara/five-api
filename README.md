<div align="center">

# Five API

### 📖 [在线文档 dromara.org/five-api](https://dromara.org/five-api/) · [English](https://dromara.org/five-api/en/)

**轻量、原生透传的多租户 AI 网关：给别人分额度、限流、审计，每一笔都算清楚**

开户、分额度、租户自管 Key，Claude Code 和 Codex 直接接入。一条命令部署，MIT 许可，没有企业版。

<strong>简体中文</strong> | <a href="README.en.md">English</a>

[![CI](https://github.com/dromara/five-api/actions/workflows/ci.yml/badge.svg)](https://github.com/dromara/five-api/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/dromara/five-api?color=brightgreen)](https://github.com/dromara/five-api/releases/latest)
[![License](https://img.shields.io/github/license/dromara/five-api?color=brightgreen)](LICENSE)
[![Image](https://img.shields.io/badge/image-ghcr.io-blue)](https://github.com/dromara/five-api/pkgs/container/five-api)
[![Docs](https://img.shields.io/badge/docs-dromara.org%2Ffive--api-blue)](https://dromara.org/five-api/)

[快速开始](#quick-start) · [使用指南](docs/USER_GUIDE.md) · [接入客户端](docs/CLIENTS.md) · [运维与升级](docs/OPERATIONS.md) · [压测报告](docs/BENCHMARK.md) · [更新记录](CHANGELOG.md)

![Five API 控制台](docs/images/dashboard.png)

</div>

---

## Five API 是什么

Five API 是一个多租户 AI 网关。你接入 OpenAI、Claude、Gemini、DeepSeek、通义千问等上游，给每个租户开户、分配美元额度；租户自己创建 Key，只能花自己的额度，每一次调用都按实际服务的渠道精确记账。

- **对外转售**：租户是你的客户。缺价不放行，逐笔可对账；记账不可用时直接拒绝，不先放行后补账。
- **企业内部**：租户是部门、团队或项目。部门预算与成本分摊、限流、请求审计与泄密排查。

它不是公开中转站：没有自助注册和在线充值，开户由平台完成；也不追求支持最多的供应商，先把账算对。

## 核心特点

| | 特点 | 说明 |
| --- | --- | --- |
| 🪶 | **轻量** | 一个镜像加 MySQL、Redis，`./service.sh deploy` 一条命令起来；也可以用 `deploy/k8s/` 里的 YAML 直接上 Kubernetes 多副本，MySQL、Redis 用外部托管；控制台内置，只有平台管理员和租户两种固定角色，没有复杂的权限模型 |
| 🔀 | **原生透传** | OpenAI、Anthropic 协议原样转发，不做协议互转，`tool_use`、thinking、流式和缓存用量与上游一致；Claude Code、Codex 改一个地址即可接入 |
| ⚡ | **高性能** | 同机每分钟 4.7–5.3 万次请求，真实渠道下首字只比直连慢 6–19 毫秒；花费进 Redis 队列后台批量入库，不在请求路径上加锁 |
| 💰 | **额度与限流** | 租户、Key 两层额度，RPM、TPM、并发限制，5 小时 / 1 天 / 7 天滚动限额；还可按模型设本月美元上限。额度用尽直接拒绝，不偷换便宜模型 |
| 🛡️ | **安全与审计** | 按 Key 保存请求内容并扫描密钥，命中的密钥入库前就打码；AI 逐条审查出报告；正文只有平台管理员能看，每次查看都留记录。审计页还有「管理事件」。IP 白名单、上游 Key 加密、管理凭证与推理 Key 分离 |
| 🏢 | **多租户管理** | 平台开户分额度，租户自管 Key 和用量；所有查询在服务端校验归属；Key 可绑定指定渠道，同一模型不同渠道不同价，按实际服务的渠道计费 |

另外，**每一笔都对得上**是整个设计的底线：扣费和日志同一事务提交，按请求号去重，不漏记也不重复扣。真实 DeepSeek 渠道 320 笔流式请求逐笔重算，**0 笔不一致**，细节见下面的[精确计费](#功能)。

![Five API 控制台](docs/images/dashboard.png)

<table>
  <tr>
    <td width="50%"><img src="docs/images/tenants.png" alt="账号管理"><br><sub><b>多租户</b>：开户、额度、共享限流</sub></td>
    <td width="50%"><img src="docs/images/keys.png" alt="租户用量"><br><sub><b>租户自助</b>：自己管 Key，看用量、账单和请求明细</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/audit.png" alt="请求审计"><br><sub><b>安全审计</b>：密钥扫描、打码指纹、AI 审查报告</sub></td>
    <td><img src="docs/images/insights.png" alt="成本洞察"><br><sub><b>成本洞察</b>：缓存命中与节省金额</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/channels.png" alt="渠道"><br><sub><b>渠道路由</b>：多渠道、健康状态、按渠道定价</sub></td>
    <td><img src="docs/images/dark.png" alt="深色主题"><br><sub><b>深色主题</b>：右上角一键切换</sub></td>
  </tr>
</table>

深色主题和中英文界面可在右上角切换。

<a id="quick-start"></a>

## 快速开始

```bash
git clone https://github.com/dromara/five-api.git && cd five-api
./service.sh deploy   # 拉取 ghcr.io/dromara/five-api，启动网关、MySQL、Redis
```

打开 `http://服务器IP:8080`，用 `admin` / `admin123` 登录（首次登录强制改密码，新密码至少 12 位，并混用大小写字母、数字、符号中的三类）。添加渠道、配置模型售价、给租户开户，租户创建 Key 后：

```bash
curl http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer sk-..." -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-flash","max_tokens":64,"messages":[{"role":"user","content":"Hello"}]}'
```

OpenAI SDK 把 `base_url` 改成 `http://服务器IP:8080/v1`，Anthropic SDK 改成 `http://服务器IP:8080`，其余代码不用动。

## 功能

<details open>
<summary><b>精确计费</b> - 每一笔都能对上，只扣一次</summary>

<br>

- **先放行、批量入库**：和 LiteLLM 一样，准入时比较 Key 和租户的已用、Redis 里待入库的花费、结果未知请求的占用与额度，不加锁、不预占；花费进 Redis 队列，后台每 0.5 秒整批写入 MySQL。同一时刻并发的请求可能一起越过余额，超出部分照实扣费。
- **记账不可用就拒绝**：读不到 Redis 里的待入库花费时返回 503 `accounting_unavailable`，上游不会被调用。
- **没配价格不放行**：模型没配售价时拒绝请求，不按 0 记账；只有显式填 0 才免费。
- **价格在请求前锁定**：中途调价不影响已发出的请求。
- **扣费、日志同一事务**：Key 扣费、租户扣费、请求日志、日用量要么都写入，要么都不写；写库失败或进程退出时整批退回重写，按请求号只扣一次；上游结果未知的请求按预估继续占着额度，等人工核对。
- **断流也计费**：客户端中途断开按已转发内容计费；上游没返回用量时按内容估算并标明来源。
- **重复提交不二次扣费**：推理请求可带 `Idempotency-Key`。同一把 Key 用同一个幂等键重试时，若第一次还在处理或已经完成，返回 409 `duplicate_request`，不会再扣一次。
- **四档计价**：输入、缓存读、缓存写、输出分别计价，图片、语音、视频可按次计价。

并发越过余额的部分照实扣费、不会少收，余额可能出现小额负数，额度用完后的新请求直接拒绝。每条保证都有自动化测试，CI 每次提交都跑：

| 保证 | 测试 |
| --- | --- |
| 待入库花费计入余额；写库失败或进程退出后整批退回，恰好扣一次 | `tests/test_fast_billing.py` |
| 多进程共享余额，每笔放行的请求恰好扣一次 | `test_two_workers_charge_every_admitted_request_exactly_once` |
| 记账不可用时拒绝，不调上游 | `test_redis_down_refuses_before_the_upstream_call` |
| 缺价不放行、不按 0 计 | `test_unpriced_model_does_not_reach_upstream`、`test_selling_quote_never_silently_prices_at_zero` |
| 价格锁定 | `test_selling_price_is_snapshotted_before_the_upstream_call` |
| 记账失败恰好恢复一次，结果未知继续占额度 | `test_accounting_rolls_back_and_recovers_exactly_once`、`test_unknown_outcome_holds_its_estimate_until_resolved` |
| 断流计费、不重放上游 | `test_real_http_stream_and_client_cancellation_releases_leases`、`test_disconnect_after_first_byte_does_not_replay_upstream` |

```bash
cd backend && ../.venv/bin/pytest -q tests/test_billing_invariants.py tests/test_billing_reliability.py tests/test_fast_billing.py
```

计费的设计细节见 [设计文档](docs/DESIGN.md) 的「额度与限流」一节。

![成本洞察](docs/images/insights.png)

</details>

<details>
<summary><b>多租户与额度限流</b> - 平台开户分额度，租户自己管 Key</summary>

<br>

- 平台管理员和租户两种固定角色；租户只能管理自己的 Key，所有查询在服务端校验归属。
- 租户和 Key 两层额度、RPM、TPM、并发限制，以及 5 小时、1 天、7 天滚动限额，额度可按月自动重置；租户下所有 Key 共享租户额度。平台还可以给 Key 和租户按模型设本月美元上限，超限只拒绝该模型。
- Key 可设 IP 白名单、可用模型、可用渠道、过期时间；明文只显示一次，可原地更换密钥（旧密钥最多再保留 7 天），撤销后保留用量记录。
- 平台可以给自己创建自用 Key，自动归入内部空间，和客户账目分开。
- 租户在 Key 页能看到自己可调用模型的价格（按 Key 的模型和渠道范围），以及哪一项额度已用尽；「账单」页签有每日花费曲线、按模型的花费分布，并按日期列出每个 Key 的请求数、已入库和尚未入库的花费，可导出 CSV。
- 账号管理一个菜单两个标签：租户账号、平台管理员；开户和重置密码生成一次性临时密码，只显示一次。使用说明见 [使用指南](docs/USER_GUIDE.md)。

![租户用量](docs/images/keys.png)

</details>

<details>
<summary><b>原生透传、按渠道定价与路由</b> - 同一模型不同渠道不同价，故障自动绕开</summary>

<br>

- 原生透传：OpenAI、Anthropic 协议请求原样转发，不做协议互转，用量口径与上游一致。一个渠道可以同时带两个协议地址，DeepSeek 这类厂商不用配两遍。
- 每个渠道按模型售价乘以价格倍率，或给单个模型设固定价；按实际服务的渠道计费。模型售价可导出 JSON，再按模型名批量写回。
- Key 可以限定渠道，只在所选渠道间选路和切换；结果未知时按候选中最贵的报价占用额度。
- 优先级分层，同层按权重、最少在途或最低延迟选路；多 Key 号池、粘性会话。故障只在同一个模型的渠道之间切换，不会悄悄换成另一个模型。渠道列表可搜索、筛选和批量启停。
- 5xx、超时、429、上游 Key 失效自动切换渠道，流式在首包前切换；连续失败自动熔断，恢复后先按比例放行，连续成功后才恢复全量；图片、视频等不幂等请求不重复提交。
- 请求日志记录上游请求 ID 和首字延迟，可按渠道筛选；超过 10000 条时改用游标翻页。

![渠道](docs/images/channels.png)

</details>

<details>
<summary><b>请求审计与泄密排查</b> - 谁发了什么，一键让 AI 逐条审查</summary>

<br>

- 按 Key 保存请求内容（不保存回复），自动扫描私钥、AWS、GitHub、Slack 等密钥，不阻断调用；命中的密钥进入队列前就打码，只留类型、位置和不可还原的 8 位指纹。
- 正文、扫描结果和报告只有平台管理员能看，租户访问一律 404；管理员每次查看正文、下载报告都留下记录。审计正文加密保存。
- 员工离职或怀疑泄密时，在审计页选中 Key，让便宜模型逐条审查最近的请求，生成可下载的审计报告；审过的不重复送审。审查结论只作参考。
- 「管理事件」列出开户、额度、Key、价格、渠道和设置等配置变更，以及谁查看过正文。

![审计报告](docs/images/audit.png)

</details>

<details>
<summary><b>模型质量</b> - 健康检测，以及默认关闭的降智检测</summary>

<br>

- 健康检测默认开启，每 15 分钟发一条很短的请求；模型广场展示实际计费价、渠道和健康状态。
- **降智检测有两种，默认都关闭**（每次运行都花真实的上游 token），对所有文本模型生效，各自开关、各自设频率：
  - **鹈鹕动图**：向每个模型发同一句话「请生成一个动画 SVG：一只鹈鹕正在骑自行车」，不给任何提示，只看画面合不合理：像不像鹈鹕、自行车是否完整、是不是真的骑在车上、腿和踏板的位置、比例，以及动起来之后轮子是否原地转、腿是否在蹬。逻辑错误会让总分封顶（缺轮子、鸟没骑在车上、动起来部件飞走、没有动画都不及格）；实测能抓出动画一开始鸟就消失、轮子脱离自行车、辐条飞到天上这类真实缺陷。展开记录能看到每一项的得分和原因，原图留在画廊里。
  - **题目测试**：每次现出 18 道新题，不出简单题，参考 IFEval、BIG-Bench Hard、GSM-Symbolic、CRUXEval、ZebraLogic 和长文检索，程序判分、谜题给部分分；分中等、困难、专家三档，强模型正常在 65–80，专家档故意会丢分，拿同一渠道自己的历史对比。
- 每次检测都记录用量和按售价估算的成本，设置里能看到最近 24 小时花了多少、每天大约要多少。它们都只是回归信号，不能证明上游真实型号，也不会自动停用渠道。

![模型质量](docs/images/quality.png)

![模型广场](docs/images/models.png)

</details>

<details>
<summary><b>接入 Claude Code、Codex</b> - 改一个地址，编码 Agent 走你的额度</summary>

<br>

Claude Code（实测 2.1.332，需要渠道带有 Anthropic 协议地址），写入 `~/.claude/settings.json`：

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://your-gateway",
    "ANTHROPIC_AUTH_TOKEN": "sk-...",
    "ANTHROPIC_MODEL": "deepseek-v4-flash",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-v4-flash"
  }
}
```

Codex（实测 0.164.0，上游需支持 Responses），写入 `~/.codex/config.toml` 后 `export FIVE_API_KEY=sk-...`：

```toml
model = "deepseek-v4-flash"
model_provider = "five"

[model_providers.five]
name = "Five API"
base_url = "https://your-gateway/v1"
env_key = "FIVE_API_KEY"
wire_api = "responses"
```

Cursor 需要公网 HTTPS 网关，尚未实测。完整说明和常见问题见 [接入教程](docs/CLIENTS.md)。

</details>

<details>
<summary><b>省钱与安全</b> - 缓存洞察、额度用尽即拒绝、密钥隔离</summary>

<br>

- 成本洞察按天看缓存命中和节省金额；Anthropic 请求可自动加缓存标记。
- 额度用尽直接拒绝，不偷换便宜模型；缺价、额度用尽、无可用渠道各有固定的状态码和错误码，额度用尽时告警通知平台。告警可发到飞书、钉钉、企业微信、Slack 或邮件；7 天内到期的 Key 每天汇总一次。
- 上游 Key 加密存储，可配置自有加密密钥，与登录密钥分离且不入库。
- 控制台支持中文和英文，浅色和深色主题。登录会话放在 HttpOnly Cookie 里，脚本仍可使用登录返回的 JWT。

</details>

### 支持的上游与接口

原生透传，不做协议互转，用量口径与上游一致。

| 渠道协议 | 常见上游 | 网关接口 |
| --- | --- | --- |
| OpenAI 兼容 | OpenAI、Gemini、DeepSeek、通义千问，以及 vLLM 等自部署服务 | `/v1/chat/completions`、`/v1/responses`、`/v1/embeddings`、`/v1/images/*`、`/v1/audio/*`、`/v1/rerank`、`/v1/videos` |
| Anthropic | Anthropic、DeepSeek 等提供 Anthropic 协议的上游 | `/v1/messages`、`/v1/messages/count_tokens` |

两种协议都提供的厂商（比如 DeepSeek）只需配**一个渠道**：填自己的协议地址，再填「另一协议地址」，Key、模型、价格、优先级共用，OpenAI 客户端和 Claude Code 各走各的地址，仍是原生透传。

`GET /v1/models` 只返回这个 Key 能用的模型。已实测的 SDK 和客户端版本见 [接入教程](docs/CLIENTS.md)。

## 和 new-api、LiteLLM 对比

| | Five API | [new-api](https://github.com/QuantumNous/new-api) | [LiteLLM](https://github.com/BerriAI/litellm) |
|---|---|---|---|
| 定位 | 平台开户，按客户或部门分账 | 公开中转站，自助注册、在线充值 | 企业内部出口，100+ 供应商 |
| 预扣费 | 不预扣，按已用加待入库花费放行；读不到 Redis 记账时拒绝 | 只预扣估算输入；余额超 10 美元跳过预扣 | 不预扣，依赖 Redis，硬上限需另开 fail-closed |
| 未配置价格 | 拒绝请求 | 返回价格错误 | 放行，按 0 记账 |
| 同机吞吐（默认配置，[实测](docs/BENCHMARK.md)） | 每分钟 4.7–5.3 万次 | 4.3–4.5 万次 | 2.8 万次 |
| 请求内容审计 | 按 Key 保存，密钥扫描，AI 审查出报告 | 日志不保存请求内容，管理员查看提问的需求标为[无计划](https://github.com/QuantumNous/new-api/issues/7609) | 可开启保存 prompt；密钥检测属[企业版](https://docs.litellm.ai/docs/enterprise) |
| 租户自管 Key、IP 白名单 | MIT 版本包含 | 支持 | 团队管理员、IP 白名单属企业版 |
| 模型质量检测 | 健康检测 + 鹈鹕动图 + 题目测试（降智，默认关闭） | 连通性和响应时间 | 连通性 |
| Redis | 记账、限流和健康状态都依赖 Redis；Redis 不可用时拒绝新的计费请求，没有第二套存储 | 依赖 Redis | 依赖 Redis |

对比依据 2026 年 10 月的公开文档和 Issue。new-api 的预扣行为见 `trust_quota_usd`，成本核算见 [#4933](https://github.com/QuantumNous/new-api/issues/4933)；LiteLLM 预算见[文档](https://docs.litellm.ai/docs/proxy/users)，缺价按 0 记账见[文档](https://docs.litellm.ai/docs/proxy/cost_tracking)。

**适合选别的情况**：需要自助注册、在线支付、兑换码，选 new-api；需要 Bedrock、Vertex 等大量供应商或协议互转，选 LiteLLM；需要动态角色、SSO 或 Helm 编排，Five API 目前不支持（Kubernetes 请用 `deploy/k8s/` 里的 YAML 多副本，外部 MySQL、Redis）。

## 性能

一台 8 核 16 GB 机器，每轮都逐笔核对扣费：

| 测试 | 结果 |
|---|---|
| 模拟环境处理上限，默认模式 | 每分钟约 6 万次（4–8 个进程），单个租户也一样；算上后台写库，持续约 3.5–4.7 万次 |
| 同机对比，算上后台写库 | Five API 每分钟 4.7–5.3 万次，new-api 4.3–4.5 万次，LiteLLM 2.8 万次；p50 延迟分别约 50、85、115 毫秒 |
| 真实 DeepSeek，同时 10–50 个流式请求 | 全部成功，首字只比直连慢 6–19 毫秒 |

测试条件、原始数据和重跑命令见 [压测报告](docs/BENCHMARK.md)。

## 部署与运维

配置都直接写在 `docker-compose.yml` 里，改完重新执行 `./service.sh deploy`：

| 配置 | 用途 |
| --- | --- |
| `MYSQL_PASSWORD` 等数据库密码 | 上线前必须改，gateway 和 mysql 两处要一致 |
| `INIT_ADMIN_USERNAME`、`INIT_ADMIN_PASSWORD` | 只在还没有管理员时创建首个账号 |
| `SECRET_KEY` | 登录令牌密钥；不填时每次重启登录失效 |
| `ENCRYPTION_KEY` | 上游 Key 的加密密钥；不填时用内置公开密钥加密，已有渠道后再设置须先迁移 |
| `WORKERS` | 进程数，默认按 CPU 核数，最多 8 |
| `ports` | 默认对外 8080 |
| `API_DOCS` | `/docs`、`/redoc`、`/openapi.json` 默认关闭，设为 `true` 后打开 |

存活探针用 `/livez`（只表示进程在听）；`/readyz` 与 `/healthz` 检查 MySQL 和 Redis，给就绪检查用。JSON 请求体默认上限 32 MB。

### Kubernetes

`deploy/k8s/` 提供直接 `kubectl apply` 的 YAML：网关 Deployment（`WORKERS=1`，按副本扩容）、Service、Ingress、独立迁移 Job 和 ConfigMap/Secret 示例。默认使用外部 MySQL 8、Redis 7（Redis 需开启持久化），不把数据库部署在同一个命名空间；迁移只跑一次，副本以 `RUN_MIGRATIONS=0` 启动，`SECRET_KEY`/`ENCRYPTION_KEY` 通过 Secret 共享。步骤和配置见 [deploy/k8s/README.md](deploy/k8s/README.md)。

<details>
<summary><b>正式上线前</b></summary>

<br>

- 前面加 HTTPS 反向代理，关闭响应缓冲、读取超时不低于 600 秒，并把代理地址写入 `FORWARDED_ALLOW_IPS`，否则 IP 白名单可被伪造来源绕过。
- 数据库和加密密钥分开备份。配置了自有 `ENCRYPTION_KEY` 时，只有数据库备份解不开渠道 Key。
- 升级时把 `docker-compose.yml` 里的镜像版本号改成新版本再部署；**从旧版本升级先看 [运维文档](docs/OPERATIONS.md)**，可能需要迁移。国内拉取 ghcr.io 慢时可本地构建同名镜像，方法见运维文档。

</details>

## 使用边界

- 没有在线支付、自助注册、SSO、组织层级和自定义角色。
- Claude Code、Codex 只实测了上面列出的版本；Cursor 未实测。
- 降智检测只是回归信号；定时检测的上游费用由平台承担。
- 计费以上游返回的用量为准，可能与厂商账单口径不同；请同时在上游账户设置预算告警。

## 参与贡献

后端 FastAPI、Tortoise ORM，前端 Vue 3、Element Plus；需要 Python 3.12、Node.js 20.19+，开发时只有 MySQL、Redis 跑在容器里：

```bash
./service.sh install   # 安装依赖，默认国内源
./service.sh start     # 后端 :5002，前端 :5001
cd backend && ../.venv/bin/pytest -q
```

| 目录 | 职责 |
| --- | --- |
| `backend/app/routers/` | 管理 API 与 OpenAI、Anthropic 推理入口 |
| `backend/app/services/` | 计费队列与结算、路由、限流、审计 |
| `backend/app/providers/` | 上游适配 |
| `backend/tests/` | 快测与连真实 MySQL、Redis 的集成测试 |
| `frontend/src/` | 管理控制台 |
| `deploy/k8s/` | Kubernetes 部署 YAML（网关多副本，外部 MySQL/Redis） |

新贡献者可以从 [good first issue](https://github.com/dromara/five-api/labels/good%20first%20issue) 开始，测试环境与约定见 [贡献指南](CONTRIBUTING.md)。

## 社区与支持

| 资源 | 入口 |
| --- | --- |
| 文档 | [在线文档](https://dromara.org/five-api/) · [使用指南](docs/USER_GUIDE.md) · [接入客户端](docs/CLIENTS.md) · [运维与升级](docs/OPERATIONS.md) · [设计说明](docs/DESIGN.md) · [压测报告](docs/BENCHMARK.md) |
| 使用问题与想法 | [Issues](https://github.com/dromara/five-api/issues) |
| 缺陷与功能建议 | [GitHub Issues](https://github.com/dromara/five-api/issues)，请附上版本、部署方式、复现步骤和脱敏日志 |
| 安全问题 | 不要公开提交 Issue，也不要附带密钥、提示词或数据库内容；按 [SECURITY.md](SECURITY.md) 用 GitHub Security Advisories 私密报告，或用不含敏感信息的 Issue 申请私下沟通 |

## 一起共同开发

对这个项目感兴趣、想一起开发的话，欢迎添加作者微信 **wxid_yv3iipfflk1w22**，**请备注「进群」**，会邀请你进入交流群。

觉得有用的话，点个 Star 让更多人看到。

## 免责声明

> [!WARNING]
> - 本项目仅供合法授权的 AI 接口管理、组织内部额度分配、用量统计与成本核算等场景使用，禁止用于任何违反法律法规或上游服务条款的用途。
> - 使用者须合法取得上游 API Key、账号和接口权限，并自行遵守上游服务条款。因违反上游条款导致的封号、扣费或其他损失，由使用者自行承担。
> - 对外提供生成式 AI 服务或转售 API 时，使用者须自行完成所在地要求的备案、许可、内容安全、实名、日志留存、税务和上游授权等合规义务，例如[《生成式人工智能服务管理暂行办法》](http://www.cac.gov.cn/2023-07/13/c_1690898327029107.htm)。
> - 请求审计会保存请求内容。在组织内部使用前，应告知员工并遵守个人信息保护等相关法律；对外服务时须依法处理客户数据。
> - 计费、用量、降智检测等数据仅供参考，可能与上游厂商的账单和实际型号不一致，不构成财务、法律或合规意见。请以厂商账单为准，并在上游账户设置预算告警。
> - 本软件按 MIT 许可「按原样」提供，不附带任何明示或暗示的担保。作者和贡献者不对使用本软件造成的任何直接或间接损失承担责任，包括但不限于资金损失、数据丢失、服务中断和第三方索赔。
> - 本项目与 OpenAI、Anthropic、Google、DeepSeek、阿里云等厂商无关联，文中提到的产品名称和商标归各自所有者所有。
>
> 使用本项目即表示你已阅读并同意以上内容。

## 许可证

[MIT](LICENSE)，可商用。
