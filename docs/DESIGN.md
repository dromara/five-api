# 产品范围、权限与管理 API

## 范围

轻量多租户 AI 网关：平台开户、分配额度、管理渠道和售价；租户只管理自己的 API Key，按实际服务渠道计费。开通、调额和收款走人工与线下流程。

不做：动态角色与权限勾选、组织/成员多层级、SSO、在线支付、租户删除/合并/转移、自助导出、上游成本与毛利核算、Helm 等多套部署方式（Kubernetes 只提供 `deploy/k8s/` 的普通 YAML 多副本示例，MySQL、Redis 使用外部服务）。Key 可以原地重置密钥，额度和历史留在原 Key 上；也可以新建后撤销旧 Key。

## 角色与凭证

| 身份 | 能力 |
| --- | --- |
| 平台管理员 | 创建租户账号，设置售价、渠道、额度、共享限流和模型范围，管理平台配置与异常；可停用或撤销客户 Key，可创建平台自用 Key |
| 租户账号 | 修改本人密码，创建、限制、停用、撤销自己的 Key，查看自己的用量和费用；不能创建账号 |
| 推理 Key | 只调用授权模型的推理接口，不能访问后台或创建 Key |

- 一个租户一个账号。角色和账号的 tenant_id 创建后不可改；客户业务启停只有 Tenant.is_enabled 一个入口。
- 管理员自用 Key 自动归内部 is_system 空间，不出现在客户列表；不提供管理员代客户建 Key 的入口。
- 管理接口用密码登录换取 JWT（默认 60 分钟，`JWT_EXPIRE_MINUTES` 可改，aud 固定 five-api-management），无刷新令牌。控制台把 JWT 放在 HttpOnly Cookie 里，脚本仍可使用响应中的令牌。每次请求从数据库读取角色、状态和 token_version，JWT 里自行添加的 role、tenant_id 无效；改密或平台重置密码撤销旧 JWT，临时密码首次登录必须修改。
- 推理 Key 随机生成，数据库只存 SHA-256 摘要和前缀，明文只在创建或更换密钥的响应中出现一次（no-store），前端关闭后清除。更换后额度和历史留在原 Key 上，旧密钥最多再保留 7 天。JWT 不能调用推理接口，推理 Key 不能访问管理接口。
- **管理令牌**是平台管理员的第二种登录方式，给脚本和集成用：`fmk_` + 48 位随机字符，只在创建时返回一次，库里只存 SHA-256 和 12 位前缀（表 `management_tokens`）。令牌权限等同所属管理员账号，没有 scope；每次请求都重新校验账号：停用、改密或重置密码（`token_version` 变化）、角色变化、需要改密，令牌立即失效。默认 90 天、最长 365 天，可撤销、可限 IP，每令牌每分钟 600 次，`last_used_at` 每分钟最多写一次。只有平台管理员能在登录会话里（输入当前密码）创建，令牌不能创建令牌。以下端点只认密码会话、令牌一律 403：`PUT /api/password`、`/api/users*`（不让令牌再造管理员）、`/api/audit/*` 和 `GET /api/logs/{request_id}/audit`（请求正文与扫描结果）、`/api/settings/metrics-token*`、`/api/tokens*`；新增路由默认接受令牌，敏感端点必须挂 `require_session`，由 `tests/test_management_tokens.py` 逐路由检查。令牌写操作的管理事件 `detail.token_prefix` 记录前缀，区分脚本和人；推理 Key（`sk-`）不能访问管理接口，`fmk_` 令牌也不能调用推理接口，管理凭证与推理 Key 始终分离。
- 上游凭据用 ENCRYPTION_KEY 加密，JWT 用 SECRET_KEY 签名，两者分开且不存数据库，见 [运维文档](OPERATIONS.md)。

## 额度与限流

- 租户额度是累计美元上限，新租户默认 0、不自动重置；只有平台能调整，调整需带 UUID operation_id（reason 选填），同一 ID 重试幂等，内容不同返回 409，不能调到低于已用加占用。
- 多个 Key 共享租户总额，Key 上限 -1 表示不另设，不会增加租户余额；撤销、新建 Key 不清空已用金额。
- 新租户默认共享 120 RPM、100,000 TPM、10 并发，可设正数或 -1 不限；Key 可设更严的限制，仍受租户限制。每个租户默认最多 100 把未撤销 Key，创建限频 20 次/分钟。
- 报价在请求前快照固定。准入比较 Key 和租户各自的已用、Redis 里待入库的花费（`five:billing:pending:*`）和结果未知请求的占用（`five:billing:held:*`），不预占、不加锁；同一时刻并发的请求可以一起越过余额，超出部分照实扣费，额度用完后新请求直接拒绝。
- Redis 读不到上述计数时返回 503 `accounting_unavailable`，不调用上游；额度不限的 Key 和租户也一样。
- 花费写入 Redis 队列，后台整批提交日志、日汇总和 Key/租户已用，同一笔在一个事务里提交，按请求 ID 去重，写库失败或 worker 退出时整批退回重写。Redis 数据丢失会丢掉尚未入库的花费，Redis 须开启持久化。
- 上游已调用后入队失败、用量缺价时，单笔改走结算记录（Settlement）在 SQL 事务里扣费，不因队列不可用丢账。上游结果未知的请求写一条 uncertain 结算记录，按预估（多个候选渠道取最贵）继续占用额度，人工核对释放或按估算计费后才解除。
- 正在处理请求的 worker 被强杀时，这些请求不会留下记录，也不扣费；正常停机会先排空请求。

## 查询边界

- 所有租户查询在服务端限定归属，跨租户详情返回 404；视频查询、下载和历史任务同样先校验 Key 归属。
- 租户的请求日志只有元数据：`GET /api/keys/logs`（列表，`key_id`、`model`、`result`、`start`、`end`、`request_id`、`client_request_id`、`before_id` 游标）和 `GET /api/keys/logs.csv`（导出，默认最近 7 天，最多 31 天或 10 万行，超过返回 422，流式输出，每次写一条 `logs.export` 管理事件，租户读不到）。固定字段白名单：请求号、时间、Key、模型、接口、流式、状态码、耗时、各类 tokens、费用、用量来源、错误来源；不含渠道、上游状态与错误原文、模型映射、成本明细、审计与扫描标记、IP、会话。平台管理员用 `GET /api/logs.csv`（更多列：租户、实际模型、渠道，同样的范围与行数上限）。`/api/logs`、`/api/audit` 对租户仍是 404。`request_logs` 有 `(tenant_id, id)`、`(tenant_id, api_key_id, id)`、`(tenant_id, created_at)` 复合索引支撑这些查询。
- 租户只有 Key 页和改密入口。模型广场、价格管理、巡检和平台日志只对管理员开放。
- 租户经 `GET /api/keys/channels` 只看到可用渠道的名称、协议、倍率、模型价格和健康状态，不含上游地址与密钥。
- 一个渠道是一个上游账号，可以带两个协议入口：自己的协议（`provider`、`base_url`）和可选的另一种协议地址（`other_base_url`，例如 OpenAI 协议渠道的 Anthropic 地址）。Key、模型、模型映射、价格倍率和固定价、优先级、权重、超时共用，所以 DeepSeek 这类两种协议都提供的厂商只需配一个渠道。路由时按请求的协议选候选，并给供应商一个只读的「渠道视图」（同一个渠道，换成该协议的地址），仍是原生透传，不做协议互转；故障切换只在同一种协议内进行。限制：熔断和健康状态按渠道记，不按协议分开，其中一个入口连续失败会让整个渠道暂停；两个协议共用同一组上游 Key，需要不同 Key 的厂商仍配两个渠道。连接检测对两个入口各做一遍，健康检测和降智检测用渠道自己的协议；视频任务只在 OpenAI 协议入口。`GET /api/keys/models`（可带 `key_id`）按租户模型范围、Key 的模型白名单和绑定渠道列出可调用模型的客户价，多个渠道价格不同时显示最高价并标 `varies_by_route`，按实际服务渠道结算；别的租户的 Key 返回 404。
- Key 和租户响应的 `exhausted` 列出当前已用尽、准入会拒绝的额度（`quota` 或 `5h`、`1d`、`7d`），租户 Key 页据此提示。

## 拒绝原因

这些拒绝在 OpenAI 和 Anthropic 响应里使用同一状态码和 `error.code`（Anthropic 的 `error` 里额外带 `code`），消息不含上游地址、密钥和渠道编号，不与 401（Key 无效）、403（模型不在白名单、租户停用）冲突：

| 情况 | 状态码 | `code` | 示例消息 |
| --- | --- | --- | --- |
| 缺价或停售 | 400 | `model_not_priced` | `Model gpt-x has no selling price; ask the platform administrator to set one` |
| 额度用尽 | 429 | `quota_exceeded`、`tenant_quota_exceeded`、`window_limit`、`tenant_window_limit`、`model_budget_exceeded`、`tenant_model_budget_exceeded` | `Tenant quota is used up; ask the platform administrator to raise it` |
| 重复提交 | 409 | `duplicate_request` | `A request with this Idempotency-Key is in progress or was already executed` |
| 无可用渠道 | 503 | `no_available_channel` | `No channel is available for model gpt-x; try again later or ask the platform administrator` |

额度用尽时不改写模型，已开始的流式请求照常完成并照实计费。拒绝时按「预算」告警事件通知平台 Webhook，写明租户、Key 和哪一项额度，同一额度 12 小时内只发一次。渠道都已尝试仍失败时，返回最后一个上游的（脱敏）错误，不属于上表。

- 日志、错误、告警中的已知凭据都会脱敏。审计正文在进入计费队列之前就把扫描命中的密钥替换为 `[REDACTED:类型#指纹]`，指纹是密钥 SHA-256 的前 8 位十六进制，只能判断两次请求是否带了同一把密钥，不能还原密钥。AI 审查只读取存库后的脱敏正文。
- 请求正文、密钥扫描结果、AI 审查和审计报告只给平台管理员。`/api/logs`、`/api/audit` 下的接口对租户账号一律返回 404，不提示资源是否存在。管理员每次读取正文（审计页按页加载、日志详情的正文）或下载报告都会写一条 `audit.view` / `audit.report_download` 管理事件，记录谁、何时、哪个 Key、涉及几条请求和时间范围。报告必须先登记成功才保存。
- 转发给租户的上游错误另外隐去平台的上游组织、项目编号和限流额度，管理员日志保留原文。只记录必要的管理事件：开户、额度、Key、价格、渠道、设置和异常处理。

## 流式与模型巡检

- 只在流式首包前切换渠道；首包后断流不重放已发出的回答。显式零用量与缺失用量分开处理，缺失字段估算并标明 `usage_source`，不承诺与厂商账单完全一致。
- 有效结束信号：Chat 的 `[DONE]` 或所有 choice 的 `finish_reason`，Responses 的 `response.completed` / `response.incomplete`，Anthropic 的 `message_stop`。缺少结束信号的 EOF 记为 `stream_incomplete`，有输出的按已知用量或估算结算，不跨渠道重放；完全没有事件的未知结果继续占用额度供核对。
- Responses `response.failed`、Chat / Anthropic 流内 `error` 记为渠道失败。SSE 已建立时客户端 HTTP 状态可能仍是 200，日志的 `status_code` 表示实际结果，`upstream_status_code` 保留上游的 200；原生错误事件脱敏后只转发一次。
- 健康检测调用实际文本推理接口（一条很短的请求），默认开启、900 秒。全局最多两个并发。它和降智检测都只是小规模回归信号，不能鉴定真实型号，也不替代业务评测；非文本模型不参与，也不因检测失败自动停用渠道。
- 降智检测有两种，对**所有文本模型**生效，**默认都关闭**，各自在「巡检设置」里开关和设频率（30 分钟到 7 天），因为每次运行都花真实的上游 token。手动检测不受开关影响。配置里没有新版确认标记（`model_checks.degradation_v2`，保存一次巡检设置时写入，不对外暴露）的，两种一律视为关闭，防止旧版遗留的「开启」在升级后悄悄花钱。
- **鹈鹕动图**（`kind=svg`，套件 `pelican-v5`）：向所有模型、每次都发**完全相同的一句话**「请生成一个动画 SVG：一只鹈鹕正在骑自行车」，不给 id、颜色、轮子脚车架这类提示，否则测的就成了提示词工程。评分只看画面是否合理，满分 100：**能正常运行 10**（合法 SVG、无脚本和外链、画出东西且在画布内）、**像不像鹈鹕 20**（头在身体上方、有脖子、头身比、眼睛、翅膀、长喙、嘴袋）、**自行车完整 20**（两个轮子、等大且在同一地面线、车架连起两轮并跨过轴距、车座和车把）、**真的骑在车上 20**（身体在轮子上方、在两轮之间、坐在车座或车架上）、**腿翅膀位置 10**（两条腿、脚踩到踏板、翅膀到车把）、**比例 10**（轮子、鸟与车、身体与轮子）、**动画合理 10**（有动画、轮子原地转、腿在蹬、腿和轮子同步、循环）。颜色、背景、渐变这类装饰不计分。
- 所有部件都靠形状和位置找出来（`services/svg_check.py`、`svg_geometry.py`，纯 Python、不渲染）：轮子是下半部分里一对大小相近、同高、约两倍直径远的圆，车架是从轮毂出发、同色首尾相接的线，鸟身是车上方最大的形状，头是它上面最圆的，腿、翅膀、嘴按位置和颜色认。找不到的部件只是不得分，不会因此判错。
- **逻辑错误给总分封顶**，其他地方画得再好也没用：缺轮子 30、找不到鸟 35、鸟没坐在车上 50、没有车架 55、两个轮子大小或高度明显不同 55、腿画了但没到踏板 65、**没有动画 60**（要求的就是动画）、**动起来后轮子的辐条或轮圈被带离自行车 45**、**动起来后鸟或车架跳出原位 50**。通过线 70，所以任何一条逻辑错误都不及格。每条封顶以一行写在记录里，写明原因。
- 动画是否合理按浏览器真实的行为计算，不是按看上去：SVG 里变换动画（`animateTransform`、CSS `transform`）会**替换**元素自己的 `transform` 属性，用 `translate()` 摆好位置的组一旦被旋转动画套上就会跳到画布角落；CSS 旋转没写 `transform-origin` 会绕画布左上角转，写了 `center` 却没写 `transform-box: fill-box` 会绕**整张画布的中心**转。这几种在 Chromium 里实测都会让轮子或鸟飞走，评分按各层动画的真实位移（旋转中间角度也采样，因为整圈旋转的首尾都是恒等变换）判断每个形状会不会离开原位。
- 鹈鹕请求带 `thinking: {"type": "disabled"}`（先思考的推理模型开着思考时一幅画要 130–180 秒、一万六千多个 token，一半以上画不完），上游不认识这个字段（HTTP 400）时退回不带它的普通请求，再因超过模型上限被拒时依次降低输出上限；每一步只在上一步返回 400 时才进行，其他错误不重试。单次最长等 240 秒（受渠道自己的超时约束，探测锁 300 秒）。仍被截断的、超时的、评分器自己出错的，记为「未得出结论」（`inconclusive`），不打分，也不当作渠道不可用；有回复但没有 SVG 的失败照常得 0 分，并记录结束原因和回复开头。旧版（v1–v4）的记录保持原样，界面标「旧标准」，不与新版分数直接比较。
- **题目测试**（`kind=capability`，套件 `questions-v3`）：**不出简单题**，会答就等于没测到。每次 18 道随机参数的新题，分三档：中等 5 题各 2 分、困难 8 题各 3 分、专家 5 题各 4 分，共 54 分，换算成 100 分。题型参考公开测试集：IFEval（可验证的指令遵循：字母限定词表、受限造句）、BIG-Bench Hard（布尔表达式、词序排序、括号补全、多步算术、物品换位追踪、说谎者链）、GSM-Symbolic / GSM-NoOp（带干扰句的应用题）、CRUXEval（预测程序输出，程序由模板生成、程序自己运行出标准答案，不执行模型写的代码）、ZebraLogic（保证唯一解的 7 人座位谜题和 4 房子逻辑格）、长文检索与精确计数（约一万 token 的文档里两跳查找，数一个单词的精确出现次数），外加二进制转换、长乘法、日期差和 9×9 数独。参数每次随机，程序判分，不用裁判模型；谜题和网格类按比例给部分分且更严（对 90% 给约 73%）。允许简短演算的题只看最后一行 `ANSWER:`。4 个题并发，整组最长 540 秒（探测锁 600 秒），超时记「未得出结论」。通过线 60；强模型正常在 65–80，专家档就是故意会丢分的，要拿同一渠道自己的历史对比。题型和判分见 `services/question_check.py`。
- SVG 原文存在 `model_probes.artifact`，只保留每个渠道模型最近 24 次，更早的只留得分；原文不进列表接口，经 `GET /api/models/probes/{id}/artifact` 以 JSON 文本返回（仅平台管理员），前端用 `<img>` 显示，不以图片响应从本站提供，脚本不会执行。一次检测约几千输出 token，费用由平台承担。

## 管理 API

开发环境后端 `http://127.0.0.1:5002`。登录后脚本用 `Authorization: Bearer <access_token>` 调用；控制台用 HttpOnly Cookie，写请求还要带 `X-Five-Console: 1`。

| 接口 | 说明 |
| --- | --- |
| `POST /api/login` | username、password，返回 access_token、expires_in、must_change_password |
| `GET /api/me` | 当前账号、角色、tenant_id 和是否需要改密 |
| `PUT /api/password` | old_password、new_password，返回新 JWT，旧 JWT 失效；管理令牌不可用 |
| `GET/POST /api/tokens`、`DELETE /api/tokens/{id}` | 仅平台、仅密码会话；列出自己的管理令牌、创建（name、expires_in_days、allowed_ips、当前密码，明文只返回一次）、撤销 |
| `GET /api/keys/logs`、`/api/keys/logs.csv` | 租户自己的请求元数据查询与导出；平台须带 `tenant_id`，否则 400 |
| `GET /api/logs.csv` | 仅平台；全平台请求日志导出，可按 `tenant_id`、`api_key_id`、`model`、`result`、`start`、`end` 筛选 |
| `POST /api/tenants` | 仅平台；创建租户及其账号，初始额度 0。只需 `username`，`name` 省略时与用户名相同，控制台不再单独填写名称。不传 `password` 时服务端生成一次性临时密码，只在本次响应的 `temporary_password` 中返回（no-store） |
| `POST /api/users`、`PUT /api/users/{id}/password` | 仅平台；创建平台管理员、重置其密码。密码规则和 `temporary_password` 返回方式与租户相同 |
| `PUT /api/tenants/{id}` | 仅平台；说明、启停、模型范围、Key 数量上限、共享限流、`model_budgets`（接口仍接受 `name`，控制台不再提供） |
| `PUT /api/tenants/{id}/quota` | 仅平台；设置累计上限，须带 operation_id，`reason` 选填；前后金额一律写入审计事件。控制台提供“增加 / 减少 / 设为总额”，提交前读取最新额度并检查不低于已用加占用 |
| `PUT /api/tenants/{id}/password` | 仅平台；重置为临时密码（默认由服务端生成并一次性返回）并撤销旧 JWT |
| `POST /api/keys` | 租户建自己的 Key；平台建平台自用 Key；归属由服务端决定 |
| `GET /api/keys`、`/api/keys/{id}` | 租户只能看到自己的 Key；从不返回已有明文 |
| `GET /api/keys/summary` | 当前租户总额度、已用、占用与可用 |
| `PUT /api/keys/{id}` | 租户可改 name、quota_total、allowed_models、expires_at、allowed_ips、rpm/tpm/并发限制、channel_ids、is_enabled。平台另外可改 `model_budgets` |
| `POST /api/keys/{id}/reset` | 更换密钥，额度和历史留在原 Key 上。`grace_seconds` 为 0 到 7 天；明文只返回一次 |
| `DELETE /api/keys/{id}` | 永久撤销，保留费用历史，不能再启用 |
| `GET /api/keys/{id}/usage` | 最近 50 条请求元数据，不含正文和凭据 |
| `GET /api/keys/bill`、`/api/keys/bill.csv` | 租户自己的账单：`start`、`end`（UTC 日期，最长 366 天，默认本月）内每个 Key 的请求数、已入库花费，以及导出时刻 Redis 中尚未入库的花费；CSV 带 `lang=zh/en`，附并发越额和尚未入库金额的说明。按租户归属过滤，不含渠道和上游信息；租户传别人的 `tenant_id` 返回 404，平台须传 `tenant_id` |
| `GET /api/logs/{request_id}/audit`、`GET /api/audit/keys/{id}/requests` | 仅平台；返回脱敏正文和 `findings`（每处遮盖的类型、JSON 路径、指纹），每次读取记一条查看事件 |
| `POST /api/audit/keys/{id}/report-downloads`、`GET /api/audit/views` | 仅平台；登记一次报告下载（`request_ids`）、按时间倒序列出查看与下载记录 |
| `POST /api/channels/{id}/test` | 仅平台；传 `{"model":"渠道内模型名"}`，分别检测模型列表、原生生成和流式接口；不传请求体时检测第一个配置模型 |

渠道检测返回 `model`、`actual_model` 和 `checks`：每项含 `kind`、`status`（passed / failed / timeout / skipped）、`status_code`、`latency_ms`、`first_text_ms`、脱敏 `error`、可选 `skip_reason`。OpenAI 渠道检测 models、chat、chat_stream、responses、responses_stream；Anthropic 渠道检测 models、messages、messages_stream。顶层 `success` 在至少有一项非跳过检查且所有非跳过项目通过时为 true，某一接口失败不代表其他接口不可用。

Anthropic 兼容渠道可能只提供 Messages 接口，模型列表返回 HTTP 404 / 405 时将该项标为 `skipped`、`skip_reason=models_endpoint_unavailable`，保留原始 HTTP 状态，并从整体判定和通过率分母中排除。401 / 403、429、5xx、超时及格式错误仍为失败；OpenAI 渠道不使用此跳过规则。

检测使用渠道内一个可用上游 Key，发起少量真实文本请求，会产生上游费用；不做跨渠道重试，不计入客户账单，也不修改熔断状态。每项最多 15 秒，共享巡检的全局两个并发、管理员每分钟 6 次限制；同一渠道模型的连接检测不能重复运行（409）。暂不检测图片、音频、视频和向量模型。

- 新密码至少 12 个字符、不超过 72 个 UTF-8 字节，并在小写、大写、数字、符号中混用至少三类；只约束正在设置的密码，登录和旧密码校验不受影响，已有账号不用改。
- 管理后台不再让管理员手输别人的密码：创建账号和重置密码默认由服务端生成 19 位一次性临时密码（排除易混字符），只在响应中出现一次，页面关闭即清除，审计事件只记录是否为生成，不记录密码。API 仍可显式传 `password`，须满足上述规则。
- 临时密码改密前只能访问本人资料和改密。
- 建 Key 超时不要自动重发：先查列表确认，找不回明文就更换密钥，或撤销后重建。
- 401：凭证缺失、过期或已撤销；403：租户访问平台接口；422：提交了不允许的字段；404：授权范围外的资源。推理接口返回 OpenAI/Anthropic 原生错误格式。

```python
import httpx
from getpass import getpass

with httpx.Client(base_url="http://127.0.0.1:5002", trust_env=False) as client:
    login = client.post("/api/login", json={"username": input("Username: "), "password": getpass()})
    login.raise_for_status()
    client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    created = client.post("/api/keys", json={"name": "my-application", "quota_total": 10})
    created.raise_for_status()
    key = created.json()["key"]  # Store in the application's secret config; it is shown only once.
```
