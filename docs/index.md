---
layout: home
hero:
  name: Five API
  text: 自托管 AI 网关
  tagline: 多渠道路由、按租户计费、原生协议透传。FastAPI + MySQL + Redis，一条命令部署。
  actions:
    - theme: brand
      text: 使用指南
      link: /USER_GUIDE
    - theme: alt
      text: 客户端接入
      link: /CLIENTS
    - theme: alt
      text: English docs
      link: /en/
    - theme: alt
      text: GitHub
      link: https://github.com/dromara/five-api
features:
  - title: 租户与额度
    details: 租户自助管 Key，看用量、账单和请求明细；额度、限流、模型范围由平台统一设定。
    link: /USER_GUIDE
  - title: 计费不漏账
    details: 快路径入队、批量落账、崩溃恢复和幂等去重，上游结果未知时继续占用额度供核对。
    link: /articles/why-billing-does-not-leak
  - title: 运维与排障
    details: 密钥与迁移、备份恢复、结算异常处理、模型巡检与价格。
    link: /OPERATIONS
  - title: 设计与边界
    details: 角色、权限、请求链路、管理 API 与查询边界。
    link: /DESIGN
---
