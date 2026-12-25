from tortoise import fields
from tortoise.models import Model


class RequestLog(Model):
    id = fields.BigIntField(pk=True)
    # One row per request: the database rejects a second charge for the same request.
    request_id = fields.CharField(max_length=36, unique=True)
    client_request_id = fields.CharField(max_length=128, default="", index=True)
    # The upstream's own ID for this call, quoted when raising a ticket with the vendor.
    upstream_request_id = fields.CharField(max_length=128, default="")
    api_key_id = fields.IntField(index=True)
    tenant_id = fields.IntField(default=0, index=True)
    api_key_name = fields.CharField(max_length=128, default="")
    channel_id = fields.IntField(null=True)
    channel_name = fields.CharField(max_length=128, default="")
    model_requested = fields.CharField(max_length=64, index=True)
    model_actual = fields.CharField(max_length=64, default="")
    provider = fields.CharField(max_length=32, default="")
    endpoint = fields.CharField(max_length=64, default="")
    prompt_tokens = fields.IntField(default=0)
    completion_tokens = fields.IntField(default=0)
    total_tokens = fields.IntField(default=0)
    cached_tokens = fields.IntField(default=0)
    cache_write_tokens = fields.IntField(default=0)
    cost = fields.DecimalField(max_digits=16, decimal_places=6, default=0)
    usage_source = fields.CharField(max_length=16, default="upstream")
    is_stream = fields.BooleanField(default=False)
    status_code = fields.IntField(default=0)
    latency_ms = fields.IntField(default=0)
    # Time to the first upstream event of a stream; 0 for non-streaming requests.
    first_token_ms = fields.IntField(default=0)
    error_message = fields.TextField(default="")
    error_origin = fields.CharField(max_length=16, default="")
    upstream_status_code = fields.IntField(default=0)
    upstream_error = fields.TextField(default="")
    ip_address = fields.CharField(max_length=45, default="")
    failed_over = fields.BooleanField(default=False)
    has_audit = fields.BooleanField(default=False)
    ai_review = fields.CharField(max_length=32, default="")
    security_hit = fields.CharField(max_length=128, default="")
    # Hash of the client session (header or conversation prefix), empty when unknown.
    session_id = fields.CharField(max_length=32, default="", index=True)
    cache_savings = fields.DecimalField(max_digits=16, decimal_places=6, default=0)
    # Prices, token buckets and line items behind cost.
    cost_detail = fields.JSONField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True, index=True)

    class Meta:
        table = "request_logs"
        # Tenant-scoped listing, per-key listing and date-range export.
        indexes = [("tenant_id", "id"), ("tenant_id", "api_key_id", "id"), ("tenant_id", "created_at")]
