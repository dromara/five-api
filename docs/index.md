---
layout: home
hero:
  name: Five API
  text: 自托管 AI 网关
  tagline: 给别人分 AI 额度，每一笔都算清楚。多渠道路由、按租户计费、原生协议透传。
  actions:
    - theme: brand
      text: 5 分钟快速开始
      link: /USER_GUIDE
    - theme: alt
      text: 客户端接入
      link: /CLIENTS
    - theme: alt
      text: English
      link: /en/
---

## 项目简介

Five API 是一个轻量、多租户、按实际用量结算的 AI 网关。它挡在 OpenAI、Claude、Gemini、DeepSeek、Qwen 等上游前面：平台管理员为每个租户开一个账号、分配美元额度，租户用自己创建的 Key 调模型，花的是自己那份预算，每一笔都能对上账。

它适合两种场景：**对外转售**——租户是你的客户，不能出现没标价却被调用、调用成功却没有扣费的请求；**公司内部**——租户是部门或项目组，需要部门预算、限额、请求审计和泄露排查。

它不是公共中转站：没有自助注册和在线充值，账号由平台开通；也不追求支持最多厂商，**把账算准优先于功能数量**。

| | 能力 | 具体是什么 |
| --- | --- | --- |
| 🪶 | **轻量** | 一个镜像加 MySQL、Redis，`./service.sh deploy` 起全部；Kubernetes 用 `deploy/k8s/` 的普通 YAML 多副本，外部 MySQL/Redis；控制台内置，只有平台管理员和租户两种固定角色 |
| 🔀 | **原生透传** | OpenAI 和 Anthropic 请求原样转发，不做协议转换，`tool_use`、思考、流式和缓存用量与上游一致；Claude Code、Codex 改一个地址就能接 |
| 💰 | **额度与限流** | 租户和 Key 两层额度、RPM、TPM、并发，以及 5 小时 / 1 天 / 7 天滚动限额；额度用完直接拒绝，不会偷偷换成便宜模型 |
| 🧾 | **计费不漏账** | 花费进 Redis 队列，每 0.5 秒整批写库；扣费、日志、日用量同一事务提交，按请求号只扣一次；读不到记账数据就拒绝请求而不是先放行后补账 |
| 🛡️ | **安全与审计** | 按 Key 保存请求正文并扫描密钥，存储前遮盖；AI 审查产出报告；只有平台管理员能看正文，每一次查看都有记录 |
| 🏢 | **多租户** | 平台开户分配额度，租户自助管 Key、看用量和账单；所有查询在服务端校验归属；同一模型在不同渠道可以不同价，按实际服务渠道结算 |
| 🔍 | **模型巡检** | 健康检测、鹈鹕动图、题目测试三种合成检查，默认只开健康检测；检测失败不会自动停用渠道 |

技术栈：FastAPI、Tortoise ORM、MySQL 8、Redis 7；控制台 Vue 3 + Element Plus。MIT 许可，没有企业版。

![控制台概览](./images/dashboard.png)

## 从这里开始

| 我想… | 读这篇 |
| --- | --- |
| 装起来、建渠道、开户、发第一把 Key、调通第一次请求 | [使用指南](/USER_GUIDE) · [英文 Quickstart](/en/quickstart) |
| 把 Claude Code、Codex、Cursor 或 SDK 接进来 | [客户端接入](/CLIENTS) |
| 查接口：认证、分页、错误码、每个端点的参数和 curl 示例 | [API Reference](/en/api) · [管理 API 一览](/DESIGN#管理-api) |
| 理解请求怎么准入、计价、选路和扣费 | [设计文档](/DESIGN) · [英文 Architecture](/en/architecture) |
| 升级、备份、密钥、结算异常、泄露处理 | [运维文档](/OPERATIONS) · [英文 Operations](/en/operations) |
| 搞清租户、渠道、客户价、结算这些词 | [中英术语表](/en/glossary) |

## 文档地图

**中文**

- [使用指南](/USER_GUIDE)：租户怎么登录、建 Key、接入、看用量和账单；管理员第一次上线和日常关注
- [客户端接入](/CLIENTS)：Claude Code、Codex CLI、Cursor 和 OpenAI / Anthropic SDK 的实测配置
- [运维文档](/OPERATIONS)：部署与升级、多进程、密钥与旧版迁移、备份恢复、结算异常、巡检和价格、故障排查
- [设计文档](/DESIGN)：产品范围、角色与凭证、额度和限流、查询边界、拒绝原因、管理 API
- [压测报告](/BENCHMARK)：与 LiteLLM、new-api 的对比和真实上游延迟

**English**

- [Quickstart](/en/quickstart)：从部署到第一次请求，八步
- [API Reference](/en/api)：三种凭证的区别、通用约定、全部管理和推理接口
- [Architecture](/en/architecture)：请求链路、计费不变量、渠道路由、模型巡检
- [Operations](/en/operations)：多进程、密钥、升级、备份、结算异常、日志导出、故障处理
- [Glossary](/en/glossary)：中英术语对照

## 截图

<table>
  <tr>
    <td width="50%"><img src="./images/keys.png" alt="租户 Key 与用量"><br><sub><b>租户自助</b>：自己的 Key、用量和账单</sub></td>
    <td width="50%"><img src="./images/tenants.png" alt="账号与额度"><br><sub><b>多租户</b>：开户、额度、共享限额</sub></td>
  </tr>
  <tr>
    <td><img src="./images/audit.png" alt="审计"><br><sub><b>审计</b>：密钥扫描、遮盖指纹、AI 审查报告</sub></td>
    <td><img src="./images/insights.png" alt="成本洞察"><br><sub><b>成本洞察</b>：缓存命中与节省</sub></td>
  </tr>
</table>

## 常用链接

- 源码与 Issue：[github.com/dromara/five-api](https://github.com/dromara/five-api)
- [更新记录](https://github.com/dromara/five-api/blob/main/CHANGELOG.md) · [贡献指南](https://github.com/dromara/five-api/blob/main/CONTRIBUTING.md)
- 运行中的网关默认不公开接口文档。设置 `API_DOCS=true` 后，`/docs` 可交互，`/openapi.json` 是原始 schema。
