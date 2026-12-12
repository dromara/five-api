from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS `management_tokens` (
    `id` INT NOT NULL PRIMARY KEY AUTO_INCREMENT,
    `user_id` INT NOT NULL,
    `name` VARCHAR(64) NOT NULL,
    `token_hash` VARCHAR(64) NOT NULL UNIQUE,
    `prefix` VARCHAR(16) NOT NULL,
    `user_token_version` INT NOT NULL,
    `allowed_ips` JSON NOT NULL,
    `expires_at` DATETIME(6) NOT NULL,
    `last_used_at` DATETIME(6),
    `revoked_at` DATETIME(6),
    `created_at` DATETIME(6) NOT NULL,
    KEY `idx_management__user_id_9205f0` (`user_id`)
) CHARACTER SET utf8mb4 COMMENT='A long-lived credential that signs a platform administrator in to the management API.';"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS `management_tokens`;"""


MODELS_STATE = (
    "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"
    "EPyLmh6+/x8UPwsC"
)
