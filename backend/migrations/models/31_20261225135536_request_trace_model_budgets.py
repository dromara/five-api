from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    # request_logs.request_id was declared unique in the model but never in the database.
    # Rows that already share an ID stay, with their costs, and are renamed to dup-<row id>
    # so they can be found; otherwise the unique index could not be built and the gateway
    # would not start. Log indexes are built online so a large table stays readable and writable.
    return """
        UPDATE `request_logs` AS `r` JOIN (
            SELECT `request_id`, MIN(`id`) AS `keep_id` FROM `request_logs`
            GROUP BY `request_id` HAVING COUNT(*) > 1
        ) AS `d` ON `r`.`request_id` = `d`.`request_id` AND `r`.`id` <> `d`.`keep_id`
        SET `r`.`request_id` = CONCAT('dup-', `r`.`id`);
        ALTER TABLE `api_keys` ADD `model_budgets` JSON;
        ALTER TABLE `tenants` ADD `model_budgets` JSON;
        ALTER TABLE `request_logs` ADD `first_token_ms` INT NOT NULL DEFAULT 0,
            ADD `upstream_request_id` VARCHAR(128) NOT NULL DEFAULT '';
        ALTER TABLE `request_logs` DROP INDEX `idx_request_log_request_d49a97`,
            ADD UNIQUE INDEX `request_id` (`request_id`), ALGORITHM=INPLACE, LOCK=NONE;
        ALTER TABLE `usage_daily` ADD INDEX `idx_usage_daily_tenant__d66d0c` (`tenant_id`, `day`),
            ALGORITHM=INPLACE, LOCK=NONE;"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE `usage_daily` DROP INDEX `idx_usage_daily_tenant__d66d0c`;
        ALTER TABLE `api_keys` DROP COLUMN `model_budgets`;
        ALTER TABLE `tenants` DROP COLUMN `model_budgets`;
        ALTER TABLE `request_logs` DROP COLUMN `first_token_ms`;
        ALTER TABLE `request_logs` DROP COLUMN `upstream_request_id`;
        ALTER TABLE `request_logs` DROP INDEX `request_id`, ADD INDEX `idx_request_log_request_d49a97` (`request_id`);"""


MODELS_STATE = (
    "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"
    "CzaFopUmP3Q+BlHpZyUD41/U9PD9/3tqbrk="
)
