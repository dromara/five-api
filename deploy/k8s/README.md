# Five API on Kubernetes

Run the gateway as multiple stateless replicas. MySQL 8 and Redis 7 are **external** managed services by default;
do not deploy them in the same Kubernetes namespace. Redis must have persistence enabled (`appendonly yes`, fsync
each second), because queued charges live there.

1. Create the namespace and the `five-api-secrets` Secret out of band (`02-gateway-secret.example.yaml` shows the keys
   and `kubectl create secret` command). Use different `SECRET_KEY` and `ENCRYPTION_KEY` values of at least 32 chars.
2. Edit `01-gateway-config.yaml` for your MySQL host and ingress source range (`FORWARDED_ALLOW_IPS`), never `*`.
3. Apply the manifests (the migration Job runs `aerich upgrade` once; gateway pods use `RUN_MIGRATIONS=0`):

```bash
kubectl apply -f deploy/k8s/00-namespace.yaml
kubectl apply -f deploy/k8s/01-gateway-config.yaml
kubectl apply -f deploy/k8s/03-gateway-migrate-job.yaml
kubectl apply -f deploy/k8s/04-gateway-deployment.yaml
kubectl apply -f deploy/k8s/05-gateway-service.yaml
kubectl apply -f deploy/k8s/06-gateway-ingress.yaml
```

4. Change `gateway.example.com` in `06-gateway-ingress.yaml` to your host and terminate HTTPS at the ingress.
   Keep proxy response buffering off and read/send timeouts at 600 seconds or more for streaming.
5. Upgrades: update the image tag in the Job and Deployment, rerun the Job first, then roll the Deployment.

`WORKERS` is fixed at `1` and capacity scales by replicas. `/livez` is the liveness probe; `/readyz` checks MySQL and
Redis and drives readiness. Each pod keeps its own `/tmp/five-metrics` directory for Prometheus multiprocess files.
