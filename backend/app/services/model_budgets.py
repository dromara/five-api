"""Monthly USD caps per model, set on a key or on a tenant for all of its keys together.

Spend is this calendar month's (UTC) usage_daily total for the requested model plus what
is still waiting in the billing queue, the same figures the quota check uses. Charges held
for an unknown upstream outcome count against the total quotas only, until resolved.
"""
from datetime import datetime, timezone
from decimal import Decimal

from tortoise.functions import Sum

from app import dependencies
from app.models import APIKey, Tenant, UsageDaily
from app.services import fast_billing


async def month_spend(scope: str, owner_id: int, tenant_id: int, models: list[str]) -> dict[str, Decimal]:
    """This month's spend per model for one key, or for a whole tenant."""
    if not models:
        return {}
    names = {model: model[:64] for model in models}
    r = await dependencies.get_redis()
    # Read pending first: a flush between the two reads is then counted twice, never missed.
    waiting = await r.mget([fast_billing.pending_key(scope, owner_id, model) for model in models])
    query = UsageDaily.filter(tenant_id=tenant_id, model__in=list(names.values()),
                              day__gte=datetime.now(timezone.utc).date().replace(day=1))
    if scope == "key":
        query = query.filter(api_key_id=owner_id)
    rows = await query.annotate(amount=Sum("cost")).group_by("model").values("model", "amount")
    stored = {row["model"]: Decimal(str(row["amount"] or 0)) for row in rows}
    return {model: stored.get(short, Decimal(0)) + Decimal(int(value or 0)) / fast_billing.MICRO
            for (model, short), value in zip(names.items(), waiting)}


async def exhausted_scope(api_key: APIKey, tenant: Tenant, model: str) -> str | None:
    """"key" or "tenant" when this month's budget for the model is used up."""
    for scope, owner in (("key", api_key), ("tenant", tenant)):
        cap = (owner.model_budgets or {}).get(model)
        if cap is None:
            continue
        spent = await month_spend(scope, owner.id, tenant.id, [model])
        if spent[model] >= Decimal(str(cap)):
            return scope
    return None
