# Five API documentation

Five API is a self-hosted AI gateway: multi-channel routing, per-tenant billing and native protocol passthrough.

## Start here

- **[Quickstart](quickstart.md)** — deploy, add a channel, set a price, open a tenant, make the first request in about five minutes.
- **[API Reference](api.md)** — credentials, conventions, and every management and inference endpoint with curl examples.
- **[Architecture](architecture.md)** — how a request is admitted, priced, routed and charged, and the invariants behind it.
- **[Operations](operations.md)** — workers, secrets, upgrades, backups, settlement exceptions, model checks and incident handling.
- **[Glossary](glossary.md)** — one term per concept, in English and Chinese.

## Other resources

- A running gateway does not publish its OpenAPI pages unless `API_DOCS=true`. Then `/docs` is interactive and `/openapi.json` is the raw schema.
- Detailed guides are in Chinese: [User guide](/USER_GUIDE), [Client setup](/CLIENTS), [Design](/DESIGN), [Benchmarks](/BENCHMARK).
- Release notes: [CHANGELOG](https://github.com/dromara/five-api/blob/main/CHANGELOG.md). Contributing: [CONTRIBUTING](https://github.com/dromara/five-api/blob/main/CONTRIBUTING.md).
