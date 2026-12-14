-- Optional, isolated-development seed ownership tracking.
-- Do not apply to production or execute until explicitly approved.

CREATE TABLE IF NOT EXISTS seed_batches (
  seed_batch_id VARCHAR(128) PRIMARY KEY,
  database_identity VARCHAR(128) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS seed_batch_records (
  seed_batch_id VARCHAR(128) NOT NULL
    REFERENCES seed_batches(seed_batch_id) ON DELETE CASCADE,
  table_name VARCHAR(64) NOT NULL
    CHECK (table_name IN (
      'categories', 'suppliers', 'customers', 'users', 'products',
      'inventory', 'purchases', 'purchase_items', 'sales', 'sale_items'
    )),
  record_id BIGINT NOT NULL,
  PRIMARY KEY (seed_batch_id, table_name, record_id)
);
