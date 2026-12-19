# Five API 开发指南

FastAPI、Tortoise ORM、MySQL 8、Redis 7；Vue 3、Element Plus。开发使用本地 Uvicorn :5002、Vite :5001，只有 MySQL/Redis 为容器。不要把日常开发切换为网关容器。

产品范围、权限与管理 API 见 [设计文档](docs/DESIGN.md)，操作见 [运维文档](docs/OPERATIONS.md)，客户端实测见 [接入教程](docs/CLIENTS.md)，压测见 [压测报告](docs/BENCHMARK.md)。

## 常用命令

- `./service.sh install`：Python 3.12 开发锁与 npm ci，默认国内源。
- `./service.sh start`：应用迁移，重新启动两个本地开发进程，保留数据库依赖。
- `cd backend && ../.venv/bin/pytest -q`：快测；真实服务使用显式隔离库环境变量。
- `cd backend && ../.venv/bin/python -m scripts.smoke_tenants --ui`：真实 HTTP/浏览器，清理自己创建的数据。
- `cd frontend && npm run build`：类型与生产构建。
- `cd backend && ../.venv/bin/aerich migrate --name description`：生成后检查 MySQL SQL。
- `python backend/scripts/release_check.py`：版本、依赖锁和发布文件检查。

用户已授权当前测试环境的迁移、清理与开发操作，不需额外备份测试数据。商用恢复流程仍需完整保留对应数据库与外置秘密。

## 必须保持的边界

- platform_admin、tenant 两种固定角色，没有动态 RBAC。租户只能管理自己的 Key，不能建账号或改归属。
- 管理员可创建平台自用 Key，自动归内部 is_system 空间；不代客户创建 Key。账号与归属不可变。
- 管理 JWT 与推理 Key 用途分离。JWT 固定 aud、短期有效，改密递增 token_version。
- 所有开放接口都在服务端校验租户范围，含历史用量、视频查询、下载和删除。
- APIKey 明文只展示一次，永久撤销保留已用；Key 新建不能恢复租户额度。
- 主密钥位于 data/secrets.json 或独立环境变量，与 JWT 密钥不同，数据库不存根密钥。网关容器不读写密钥文件：未配置时 JWT 每次启动随机、上游 Key 用内置公开密钥加密（同 new-api 默认安全级别），改用自有密钥用 migrate_secrets --from-default。旧版升级使用 app.migrate_secrets。

## 请求与结算

内部 UUID → Key/租户状态、模型、IP、RPM → 候选路由 → selling_quote 快照 → 两层 TPM、额度准入、两层并发 → 上游 → 扣费 → 后台恢复。

计费只有一种（同 LiteLLM，无 BILLING_MODE）：准入比较 quota_used + Redis 待入库花费 + held 占用，不加锁，并发可越过余额；读不到 Redis 计数返回 503 accounting_unavailable，不调上游；有报价的花费 RPUSH 到 five:billing:queue 并累加 pending 计数，fast_billing.flush_loop 每个 worker 用 Lua 移入自己的 processing 列表，整批写日志、usage_daily、quota_used 后再删列表、减 pending；失败退回队列，死 worker 的列表由 recover_orphans 退回，按 request_id 去重保证只扣一次。缺价、入队失败、无预算的内部调用走 Settlement 并 SQL 事务结算；上游结果未知写 uncertain Settlement 并按预估累加 five:billing:held，恢复循环按 Settlement 占用重建 held 计数。

事务锁顺序统一为 Tenant → APIKey → Settlement。同一笔的 Key、租户扣费、请求日志和 usage_daily 必须同时提交。结算失败不能让已完成的上游调用重放；未知结果继续占用供核对。滚动限额的 Redis team 前缀保留用于继承旧数据。

客户价按实际服务渠道计算：渠道 price_overrides 有该模型时用固定价，否则 ModelPrice × 渠道 price_multiplier（没有内置参考目录，未配售价即拒绝）；ModelPrice 停用时即使有固定价也拒绝。Key channel_ids 非空时只在其中选路和故障切换，结果未知时按候选中最贵的报价占用。不记录上游成本。报价缺失不静默记 0，显式零价有效。缓存读、缓存写、输入、输出分别计量；Anthropic input_tokens 不含缓存，要先补齐为 OpenAI prompt_tokens 口径。

一个渠道可以同时带两个协议地址（`provider`/`base_url` 是它自己的协议，`other_base_url` 是同一个上游账号在另一种协议上的地址）：Key、模型、价格、优先级和健康共用，路由按请求的协议用对应的地址，仍是原生透传，不做协议互转。故障只在同一个模型的渠道之间切换，不换模型（已移除模型回退链：请求哪个模型就用哪个、按哪个计费）。流式仅首包前切换；清理须保留 anyio shield，正确处理取消。显式 0 用量与缺失用量分开记录，缺失字段估算并标明 usage_source。

## 模型巡检与界面

model_checks 为合成检查，model_monitor 每个 worker 都运行定时循环、按周期用 Redis 认领执行，ModelProbe 持久化结果。默认健康 900 秒；降智检测分鹈鹕动图（kind=svg，pelican-v5）和题目测试（kind=capability，questions-v3），对所有文本模型生效，默认都关闭、各自设频率，新版确认标记 model_checks.degradation_v2 缺失时一律按关闭（旧版遗留的开启不能让升级后悄悄花钱）。Redis 锁与全局两个并发租约避免重复。鹈鹕对所有模型只发同一句话「请生成一个动画 SVG：一只鹈鹕正在骑自行车」、不给任何提示，评分只看画面是否合理（services/svg_check.py、svg_geometry.py，纯 Python 不渲染，部件靠形状位置找，逻辑错误给总分封顶，动画按浏览器真实位移算），题目只出中等及以上的题、参考 IFEval/BIG-Bench Hard/GSM-Symbolic/CRUXEval/ZebraLogic，由 services/question_check.py 随机生成并程序判分；每次检测记录用量与按售价估算的成本（不是上游成本，网关不记录上游成本价）。不能把模型自报名称、题目或动图得分当成型号证明，也不因这些检测失败自动停用渠道。

菜单统一在 frontend/src/config/navigation.ts，按用途分组：概览（概览、成本洞察）；渠道与模型（渠道、模型广场、模型质量）；计价与分组（模型售价、模型分组，是客户价格和 Key 可用模型的配置，不是上游）；客户与接入（账号管理、接入指南、API Key，租户只看到 API Key，组名显示为「接入」）；日志与安全（请求日志、审计、安全）；系统（系统设置）。「账号管理」是一个菜单，租户账号和平台管理员是其中两个标签页（`/accounts?tab=tenants|admins`，旧的 `/tenants`、`/admins` 重定向过来）。「模型质量」放健康检测、鹈鹕动图、题目测试的状态、得分、成本和巡检设置，模型广场只看价格和渠道。设置分配置、路由、告警、监控四组；结算仅在失败/未知异常时显示处理入口。CSV 账单对账已移除。

## 变更约定

Python 依赖只有 backend/requirements.txt 一个文件，全部 == 固定版本并审计；Docker 与本地安装均走阿里云源。记录用户可见变化、迁移和兼容边界，更新 CHANGELOG；发布标签需匹配 0.4.0 等实际版本。测试不得清理其他数据库或 Redis 全库，不记录秘密。详情见 CONTRIBUTING.md。

## 推送前检查

推送代码或打 tag 前，照 [docs/maintainers/pre-push-check/README.md](docs/maintainers/pre-push-check/README.md) 跑 `leak_check.py` 并查看新增图片；有 BLOCK 不推送。

## 处理 PR

用户让你审查、验证、合并外部 PR，或问合并后怎么办时，完整阅读并照做 [docs/maintainers/handle-pr/README.md](docs/maintainers/handle-pr/README.md)，风险清单和评论模板在同目录的 `checklist.md`、`templates.md`。
