-- Add durable duplicate-request protection for checkout operations.
-- Apply only after backup and explicit approval for an isolated development database.

ALTER TABLE sales
  ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128);

ALTER TABLE sales
  ADD COLUMN IF NOT EXISTS request_hash VARCHAR(64);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'chk_sales_request_hash_length'
      AND conrelid = 'sales'::regclass
  ) THEN
    ALTER TABLE sales
      ADD CONSTRAINT chk_sales_request_hash_length
      CHECK (request_hash IS NULL OR LENGTH(request_hash) = 64);
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_user_idempotency
  ON sales(user_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

ALTER TABLE purchases
  ADD COLUMN IF NOT EXISTS created_by_user_id BIGINT
  REFERENCES users(user_id) ON DELETE SET NULL;

ALTER TABLE purchases
  ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128);

ALTER TABLE purchases
  ADD COLUMN IF NOT EXISTS request_hash VARCHAR(64);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'chk_purchases_request_hash_length'
      AND conrelid = 'purchases'::regclass
  ) THEN
    ALTER TABLE purchases
      ADD CONSTRAINT chk_purchases_request_hash_length
      CHECK (request_hash IS NULL OR LENGTH(request_hash) = 64);
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_purchases_user_idempotency
  ON purchases(created_by_user_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;
