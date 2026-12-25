"""The record of configuration changes, for platform administrators signed in with a password."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.models import ManagementEvent, Tenant, User
from app.services.auth import require_platform_admin, require_session

router = APIRouter(prefix="/api/management-events", tags=["management-events"],
                   dependencies=[Depends(require_session)])


@router.get("")
async def list_events(
    size: int = Query(50, ge=1, le=200), before_id: int | None = Query(None, ge=1),
    action: str | None = Query(None, max_length=64), actor_id: int | None = None, tenant_id: int | None = None,
    start: datetime | None = None, end: datetime | None = None, _: User = Depends(require_platform_admin),
):
    """Newest first. Pass the last id as before_id for the next page."""
    query = ManagementEvent.all()
    if action:
        query = query.filter(action__startswith=action)
    if actor_id is not None:
        query = query.filter(actor_id=actor_id)
    if tenant_id is not None:
        query = query.filter(tenant_id=tenant_id)
    if start:
        query = query.filter(created_at__gte=start)
    if end:
        query = query.filter(created_at__lte=end)
    page = query.filter(id__lt=before_id) if before_id else query
    events = await page.order_by("-id").limit(size)
    actors = dict(await User.filter(id__in={e.actor_id for e in events}).values_list("id", "username"))
    tenants = dict(await Tenant.filter(id__in={e.tenant_id for e in events}).values_list("id", "name"))
    return {"total": await query.count(), "items": [
        {"id": e.id, "action": e.action, "actor_id": e.actor_id, "actor": actors.get(e.actor_id, f"#{e.actor_id}"),
         "tenant_id": e.tenant_id, "tenant": tenants.get(e.tenant_id, ""), "target_id": e.target_id,
         "detail": e.detail, "created_at": e.created_at.isoformat()}
        for e in events
    ]}
