---
layout: home
hero:
  name: Five API
  text: 自托管 AI 网关
  tagline: 多渠道路由、按租户计费、原生协议透传。FastAPI + MySQL + Redis，一条命令部署。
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
- [路线图](/ROADMAP)：发版节奏和待办方向
- [为什么计费不会漏钱](/articles/why-billing-does-not-leak)：入队、批量落账、恢复和幂等去重的完整说明

**English**

- [Quickstart](/en/quickstart)：从部署到第一次请求，八步
- [API Reference](/en/api)：三种凭证的区别、通用约定、全部管理和推理接口
- [Architecture](/en/architecture)：请求链路、计费不变量、渠道路由、模型巡检
- [Operations](/en/operations)：多进程、密钥、升级、备份、结算异常、日志导出、故障处理
- [Glossary](/en/glossary)：中英术语对照

## 常用链接

- 源码与 Issue：[github.com/dromara/five-api](https://github.com/dromara/five-api)
- [更新记录](https://github.com/dromara/five-api/blob/main/CHANGELOG.md) · [贡献指南](https://github.com/dromara/five-api/blob/main/CONTRIBUTING.md)
- 运行中的网关自带接口文档：`/docs`（可交互）和 `/openapi.json`（原始 schema）
