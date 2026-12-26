# 部署、升级与故障处理

## 开发与单机发布

日常开发使用 `./service.sh start`，Uvicorn 5002、Vite 5001；脚本只启动 MySQL、Redis 依赖容器，不启动网关容器。运行版本见控制台或镜像标签。`/docs`、`/redoc`、`/openapi.json` 默认关闭，需要时设 `API_DOCS=true`。修改依赖后重跑 `./service.sh install`。

发布使用根目录 Dockerfile 与 Compose。镜像基础层固定摘要，Python 依赖全部固定在 backend/requirements.txt，pip 与 npm 分别走阿里云 PyPI 镜像和 npmmirror，运行用户为 UID/GID 10001。

### 多进程

镜像以 `uvicorn --workers N` 启动多个进程共享同一端口，worker 退出由 Uvicorn 自动拉起。N 默认为容器可用 CPU 核数，最多 8；在 Compose gateway 的 environment 填 `WORKERS` 可改。Kubernetes 等按副本扩容的环境建议 `WORKERS: 1`，多开副本。

- 花费先进 Redis 队列 `five:billing:queue`，每个 worker 每 0.5 秒取最多 500 笔整批写库，待入库金额记在 `five:billing:pending:*`，结果未知请求的占用记在 `five:billing:held:*`，准入时都计入余额；同一时刻并发的请求可能一起越过余额，但不会多扣。读不到这些计数时请求返回 503 `accounting_unavailable`，不调用上游。
- worker 正在写的批次放在自己的 `five:billing:processing:<id>`，写库失败退回队列；worker 崩溃后由其他 worker 按心跳判断并退回，已入库的按请求 ID 跳过。正常停机会先把队列写完。Redis 必须开启持久化（Compose 已开 AOF，每秒刷盘），否则 Redis 丢数据会丢掉还没入库的花费。
- 每个 worker 在 Redis 写 `five:process:<id>` 心跳（默认 60 秒过期，`PROCESS_STALE_SECONDS`）。旧版本留下的已发往上游的预占记录由其他 worker 标为未知结果并继续占用。被强杀的 worker 上正在处理的请求不留记录。
- 结算恢复、额度重置、日志清理、模型巡检和渠道探测用 Redis `SET NX` 按周期认领，同一周期只有一个 worker 执行。
- 所有 worker 必须使用同一个 SECRET_KEY：不填时入口脚本在容器启动时随机生成一个并传给全部 worker，重启容器后仍需重新登录。
- 每个 worker 有独立的 MySQL 连接池，默认上限 `200 / WORKERS`（10–50 之间），可用 `MYSQL_POOL_SIZE` 指定。Compose 中的 MySQL 设为 `--max-connections=500`；使用外部 MySQL 时确保 `max_connections` ≥ 容器数 × WORKERS × 连接池上限再加余量。
- `/metrics` 汇总全部 worker（`PROMETHEUS_MULTIPROC_DIR`，镜像已设置）。

性能见 [压测报告](BENCHMARK.md)：模拟环境下 8 核机器每分钟约 6 万次，单个租户也一样。真实 DeepSeek 渠道下网关让首字只慢约 20 毫秒以内。

留意磁盘：MySQL 默认保留 30 天 binlog，高流量下增长很快，压测中数万次请求就写出了 1GB。磁盘写满时 MySQL 和 Redis 都停止写入，请求和结算会卡住。生产环境要监控磁盘，空间紧张时可执行 `PURGE BINARY LOGS BEFORE NOW() - INTERVAL 3 DAY` 清理旧 binlog。

- `./service.sh deploy`：拉取 Compose 中的发布镜像 `ghcr.io/dromara/five-api:<版本>` 并启动，不需要预先生成任何配置。升级时把镜像版本号改成新版本再执行。国内拉取 ghcr.io 较慢时，可在本地 `docker build -t ghcr.io/dromara/five-api:<版本> .` 构建同名镜像，部署会直接使用它。
- 网关对外开放 8080 端口，客户端直连时 Key 的 IP 白名单直接按真实来源 IP 判断。MySQL、Redis 端口只绑定本机。
- 网关容器无状态，可随时重建。MySQL、Redis 数据位于 `data/mysql`、`data/redis`。
- `/livez` 只表示进程在听，镜像探针和 Kubernetes liveness 用它。`/readyz` 与 `/healthz` 相同，检查 MySQL 和 Redis，给 readiness 用。依赖抖动时不要用 `/healthz` 做存活探针，否则会被误杀重启。镜像探针 4 秒超时。
- Compose 给网关 40 秒退出时间，Uvicorn 请求排空上限 30 秒，再处理后台收尾。未完成的账务记录由下次启动恢复。

### Kubernetes

`deploy/k8s/` 提供直接 `kubectl apply` 的 YAML，不依赖 kustomize 或 Helm：`00-namespace.yaml` 建命名空间，`01-gateway-config.yaml` 是 ConfigMap（外部 MySQL 地址、`FORWARDED_ALLOW_IPS` 等），`02-gateway-secret.example.yaml` 示例 Secret 字段，`03-gateway-migrate-job.yaml` 是独立迁移 Job，`04-gateway-deployment.yaml` 启动多副本网关（`WORKERS=1`、`RUN_MIGRATIONS=0`），`05-gateway-service.yaml` 和 `06-gateway-ingress.yaml` 暴露 HTTP。

- MySQL 8 和 Redis 7 默认使用外部托管服务（Kubernetes 外或集群外），不随网关一起部署；Redis 必须开启 `appendonly yes` 并每秒刷盘。
- 所有 Pod 共享同一个 `SECRET_KEY` 和 `ENCRYPTION_KEY`（从 Secret 注入），否则登录令牌无法跨副本校验；`FORWARDED_ALLOW_IPS` 填 Ingress 控制器 Pod/节点网段，禁止 `*`。
- 升级时先更新迁移 Job 和 Deployment 的镜像标签，重跑 Job 完成 `aerich upgrade`，再滚动 Deployment；Job 完成后可删除，`ttlSecondsAfterFinished` 自动清理。
- 探针：`/livez` 存活、`/readyz` 就绪（检查 MySQL 和 Redis）；`terminationGracePeriodSeconds` 45 秒，配合 `preStop` 的 10 秒等待排空流式请求。
- 每个 Pod 独立挂载 `/tmp` `emptyDir` 供 `PROMETHEUS_MULTIPROC_DIR` 使用；Prometheus 抓取 `/metrics` 时按「系统设置」里的令牌带 Bearer。
- 完整步骤见 [deploy/k8s/README.md](../deploy/k8s/README.md)。

## 网络

网关前面有反向代理或负载均衡时，只把这些受控来源写入 `FORWARDED_ALLOW_IPS`，不能使用 `*`，否则客户端可伪造来源 IP 绕过 Key 的 IP 白名单。Compose 部署时在 gateway 的 environment 里添加 `FORWARDED_ALLOW_IPS`；本机反代经发布端口到达容器的来源是 Compose 网络的网关地址（`docker network inspect five-api_default` 查看），不是 127.0.0.1。代理需关闭响应缓冲，读取超时不低于 600 秒以支持流式响应。

公共上游默认要求 HTTPS；本机、私网和内部 DNS 可使用 HTTP 接 vLLM 等服务。开发确需访问公网 HTTP 时可显式设置 `ALLOW_INSECURE_UPSTREAMS=true`。上游 URL 不接受用户名密码或查询参数，凭据填写在渠道 Key 字段。

## 密钥与旧版迁移

两种外部秘密用途独立：

| 配置 | 用途 |
| --- | --- |
| SECRET_KEY | 管理 JWT 签名 |
| ENCRYPTION_KEY | 渠道 Key、告警地址和签名秘密的加密 |
| SECRETS_FILE | 包含 jwt_secret、encryption_key 的 JSON 文件 |

本地开发未配置环境变量时，全新数据会自动生成 `data/secrets.json`。已有密文时，密钥缺失或不匹配会拒绝启动；不能删除后重新生成。

镜像设置 `SECRETS_FILE` 为空，网关容器不读写密钥文件，两个密钥都可不填，与 new-api 默认方式一致：

- 不填 SECRET_KEY：每次启动随机生成，重启或重建容器后需重新登录。
- 不填 ENCRYPTION_KEY：上游 Key 用代码内置的公开密钥加密，数据库泄露即等于上游 Key 泄露。
- 需要更高安全时，在 Compose 的 gateway environment 填入两个至少 32 位、互不相同的随机值，并与数据库分开保管。已用内置密钥保存过渠道时，先填好 ENCRYPTION_KEY，执行 `docker compose run --rm --no-deps gateway python -m app.migrate_secrets --from-default` 重新加密，再启动网关；否则启动会因无法解密而拒绝。

旧版 Compose 把密钥放在 `gateway_secrets` 卷里。升级前在旧网关运行时导出 `/var/lib/five-api/secrets.json`，把其中 jwt_secret、encryption_key 分别填入新 Compose 的 SECRET_KEY、ENCRYPTION_KEY 后再启动。

从旧版数据库 `system_settings.app_secret` 升级：

1. 停止旧网关，按下一节保留数据库与旧秘密。
2. 使用新代码执行 `aerich upgrade`，应用迁移 18–22。
3. 执行 `python -m app.migrate_secrets`；Compose 对应 `docker compose run --rm --no-deps gateway python -m app.migrate_secrets`。
4. 迁移先生成外置秘密文件，再用一个数据库事务重加密渠道、告警等密文并删除数据库旧根密钥。失败时保留文件，修复原因后重跑，不要换一套文件。
5. 启动网关，验证登录、渠道解密、两个租户、Key 创建、推理和费用。

如果秘密仅在旧文件中，本地执行 `python -m app.migrate_secrets --legacy-secret-file ../data/.secret_key`。容器中执行时需将旧文件只读挂载供迁移命令读取，新密钥取自 Compose 的 ENCRYPTION_KEY，未填则用内置密钥。不要把文件内容放进命令行参数或工单。旧管理 JWT 需重新登录。

迁移 18 不提供自动降级：旧账号到租户的映射无法可靠反推。迁移 19–22 加入账务记录、用量来源、限流、模型检测、倍率和平台自用 Key 标记。旧自定义角色进入停用租户等待人工核对，旧 roles 表不再参与授权。

## 备份和恢复

当前开发测试数据按用户授权不额外备份。下面流程用于真实商用数据；自动化恢复测试仅使用专用隔离库。

数据库和密钥文件分开保存，限制访问并在独立位置保管。配置了自有 ENCRYPTION_KEY 时，仅有数据库备份不能解密渠道 Key；使用内置密钥时数据库备份须按含上游 Key 对待。

停止网关后，在受控终端设置 `umask 077`，使用现有数据库账号执行：

```bash
docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysqldump -u "$MYSQL_USER" --no-tablespaces --single-transaction "$MYSQL_DATABASE"' > mysql.sql
cp .env five-api.env
```

两份文件分开加密保存。Redis 里有待入库花费、结果未知占用、视频任务和滚动窗口数据，备份前先停网关让队列写完，并一并保留 Redis 数据目录；丢失 Redis 会丢失这些状态，不影响已提交的 SQL 账单。

恢复时保持网关停止，将 SQL 导入选定数据库，把对应的 `.env` 放回项目根目录并设为 0600，再运行匹配版本的迁移与启动。涉及不兼容 schema 时，恢复整套对应版本数据和秘密，不能只回退镜像。

验收覆盖全新 0→22 迁移、旧 17→22 升级、隔离库 mysqldump/恢复及密文解密。不会清理其他数据库。

## 结算异常

后台保留自动结算与重试，不常驻独立「结算恢复」页签。系统设置仅在存在 failed、uncertain 记录时显示异常入口。

- reserved：旧版本的请求预占，升级后不再产生。
- pending：花费无法入队（缺价、入队失败等）时保存的实际用量，等待事务扣费。失败按有限退避重试。
- settled：Key、租户、日志、日汇总已一起提交；重复恢复不重复扣费。
- failed：自动重试耗尽，或定价计算异常，保留占用等待处理。
- uncertain：上游可能已执行但没有可信结果，保留估算占用（同时计入 Redis `five:billing:held:*`），处理后解除。
- released：已确认可释放；不改写历史已用金额。

已知实际费用使用 retry；未知结果与上游核对后，可以记录原因释放或按保存的估算计费。对应平台接口 `/api/settlements/{id}/retry`、`/resolve`。上游执行与本地落库之间存在故障窗口，不能承诺上游调用恰好一次。

`five_settlements_waiting{state="failed"}`、`state="uncertain"` 为 Prometheus 关注指标，重试计数为 `five_settlement_retries_total`。

## 模型巡检与价格

模型广场的「巡检设置」控制全平台定时检测，分三种：**健康检测**（默认开启，15 分钟，一条很短的请求）、**鹈鹕动图**和**题目测试**（两种降智检测，**默认都关闭**，各自设开关和频率，30 分钟到 7 天）。启动后先等待 15 秒，后台每轮扫描到期任务；最多同时两个检测，繁忙时排队顺延。最近结果持久化，重启不会立即重复整轮。停用渠道、非文本模型不参与；手动检测不受开关影响。

**降智检测会花钱，所以默认关闭，请按需开启**：每次运行对每个启用渠道的每个文本模型各发一轮请求。实测（DeepSeek V4，关闭深度思考后）鹈鹕约 2000 输出 token、6–20 秒，flash 约 $0.002、pro 约 $0.008 一次；题目测试 18 道题约 1 万输入加 6000–9000 输出 token，flash 约 $0.012、pro 约 $0.04 一次。每小时全开、6 个渠道模型，一天可达几十美元。「巡检设置」里会显示最近 24 小时检测的估算花费（按售价折算，不是上游账单），并按最近一次的实际花费估算每天要多少，选频率前先看一眼。

**升级注意**：旧版降智参考默认开启，且新版题目测试的单次成本是旧版的上百倍。为避免升级后悄悄花钱，数据库里没有新版确认标记的配置一律视为两种降智检测都关闭（频率保留），需要在「巡检设置」里保存一次才按你选的开关生效。迁移新增 `model_probes.artifact`（SVG 原文，只保留每个渠道模型最近 24 次）、`usage`、`cost` 三个可空列，降级会丢掉其中的数据。

健康检测会调用实际文本推理端点。降智检测用固定规则和程序判分，不用裁判模型，不用于鉴定型号或自动停用渠道。检测产生平台上游费用，不扣客户额度；记录位于 model_probes，默认没有租户访问权限。

客户价 = 模型售价 × 渠道价格倍率；渠道为某模型设了固定价时直接用固定价。请求开始时按候选渠道各自快照报价，结果未知时按最贵的候选占用，按实际服务渠道结算。没有内置参考价，未配置售价的模型直接拒绝（400 `model_not_priced`）。

迁移 24 把模型售价的倍率乘进单价后删除倍率列，客户价不变；删除渠道上游成本表、成本倍率、分时规则和日志、日汇总的 upstream_cost。所有渠道倍率为 1、所有 Key 不绑定渠道，行为与升级前一致。降级只恢复列结构，渠道倍率、固定价和 Key 渠道绑定会丢失，上游成本不可恢复。

## 管理令牌与日志导出

- 升级会应用迁移 28（`request_logs` 三个复合索引）和 29（新表 `management_tokens`）。给大表加索引会花一些时间，期间 `request_logs` 读写不受影响但会有额外 IO，请选低峰期。回滚会删除索引和令牌表，令牌全部失效。
- 管理令牌（`fmk_`）在「系统设置 → API 令牌」创建和撤销；每个管理员最多 20 个有效令牌。轮换：先建新令牌、换到脚本里、确认旧令牌「最后使用」不再更新后再撤销。怀疑泄露立即撤销；改密或停用账号会让该账号的全部令牌立即失效。审计页「管理事件」列出配置变更，`token.create` / `token.revoke` 记录名称和前缀，令牌发起的写操作带 `token_prefix`。接口是 `GET /api/management-events`，只接受平台管理员的密码会话。
- 日志导出（租户 `/api/keys/logs.csv`、平台 `/api/logs.csv`）流式输出，内存占用与行数无关；超过 31 天或 10 万行返回 422。导出受 `LOG_RETENTION_DAYS`（默认 90，0 为不清理）限制，更早的记录已被清理。每次导出写一条 `logs.export` 管理事件。

## 登录、请求上限与告警

- 控制台登录把会话放在 HttpOnly Cookie `five_session` 里，脚本仍可用登录返回的 JWT。Cookie 写请求必须带 `X-Five-Console: 1`，否则返回 403。`POST /api/logout` 清除 Cookie。
- JSON 请求体默认上限 32 MB（`BODY_MAX_JSON_MB`），上传 100 MB（`BODY_MAX_UPLOAD_MB`），超出返回 413。
- 推理请求可带 `Idempotency-Key`。同一把 Key 用同一个幂等键重试时，若第一次还在处理或已经完成，返回 409 `duplicate_request`，并带 `x-should-retry: false`，不会再扣一次。
- Key 和租户可以设 `model_budgets`（模型名到本月美元上限）。超过后该模型的新请求被拒绝，其他模型不受影响。
- `POST /api/keys/{id}/reset` 更换密钥，额度和历史留在原 Key 上。`grace_seconds` 为 0 到 7 天，宽限期内旧密钥仍可用。响应不缓存，明文只出现一次。
- 告警除飞书、钉钉、企业微信和通用 JSON 外，支持 Slack Incoming Webhook（`{"text":"..."}`）和邮件。邮件收件人写在地址栏，逗号分隔；发信需要 `SMTP_HOST`、`SMTP_PORT`、`SMTP_USER`、`SMTP_PASSWORD`、`SMTP_FROM`，`SMTP_SECURITY` 为 `starttls`、`ssl` 或 `none`。未配置 SMTP 时邮件渠道测试会报错。7 天内到期的 Key 每天汇总一次。

## 升级与表结构

容器启动时执行迁移，升级期间需要停写或接受短暂不可用。大表变更按 expand–contract：先加可空列或新表，新旧代码都能跑，再回填，最后才删旧列。给已有大表加索引使用 `ALGORITHM=INPLACE, LOCK=NONE`，选低峰期，期间读写继续，但会有额外 IO。

迁移 31：`request_logs.request_id` 改为唯一。已经重复的行保留费用，请求号改成 `dup-<行号>` 以便查找。新增 `api_keys.model_budgets`、`tenants.model_budgets`、`request_logs.first_token_ms`、`request_logs.upstream_request_id`，以及 `usage_daily (tenant_id, day)` 索引。降级会去掉这些列和唯一约束，重复请求号的改名不会自动恢复。

Redis 是记账、限流、并发和健康状态的硬依赖。Redis 不可用时，读不到待入库花费的请求返回 503，不会改走数据库凑合放行。单机 Redis 故障会让网关停止接新的计费请求，需要按 Redis 自身的持久化和恢复来准备，网关本身不提供第二套记账存储。

## 泄露和故障排查

推理 Key 泄露：立即重置密钥（可留宽限期让应用切换）或撤销后新建 Key。重置和新建都不恢复已用额度。账号凭据泄露：在租户账号或平台管理员页点“重置密码”，系统生成新的临时密码并撤销旧 JWT，对方下次登录必须改密；临时密码只显示一次，请用私密渠道转交。上游 Key 泄露：在厂商侧撤销并更新渠道；外置秘密泄露需要人工安排重新加密与会话失效，没有自动轮换服务。

按响应 X-Request-ID 查日志。客户端提供的 ID 单独记录，不用作结算幂等键。日志区分 upstream、estimated、mixed、legacy 用量来源。缺失报价、认证依赖、额度校验故障均不默认放行。
