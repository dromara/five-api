from tortoise import fields
from tortoise.models import Model


class ManagementToken(Model):
    """A long-lived credential that signs a platform administrator in to the management API.

    Only the sha256 of the secret is stored. It is valid only for the token_version the account
    had when it was issued, so a password change or reset ends it at once.
    """
    id = fields.IntField(primary_key=True)
    user_id = fields.IntField(db_index=True)
    name = fields.CharField(max_length=64)
    token_hash = fields.CharField(max_length=64, unique=True)
    prefix = fields.CharField(max_length=16)
    user_token_version = fields.IntField(default=0)
    allowed_ips = fields.JSONField(default=list)
    expires_at = fields.DatetimeField()
    last_used_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "management_tokens"
