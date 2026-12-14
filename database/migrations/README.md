# Database migrations

Apply migrations only after verifying the target database. Never apply
development seed migrations to Neon or production.

For each migration:

1. Back up the database.
2. Review the SQL.
3. Apply the forward migration once.
4. Verify the constraint and representative records.
5. Do not rerun destructive operations or reset data.

## 001 - Role compatibility

Forward migration: `001_role_compatibility.sql`

This migration:

- preserves every user record;
- preserves every password hash;
- stops without changing accounts if `staff` or any unexpected role exists;
- sets the approved default role to `cashier`;
- replaces the role constraint with `admin`, `manager`, and `cashier`.

The `staff` mapping must be reviewed manually. The migration reports the
number of legacy accounts and does not infer whether they should become
`cashier` or `manager`.

Rollback, if needed and explicitly approved:

```sql
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE users
  ADD CONSTRAINT users_role_check
  CHECK (role IN ('admin', 'staff'));
```

This rollback is not a role remapping operation. It only restores the old
constraint; manual role review is still required for any account that is not
`admin` or `staff`.

## 002 - Checkout idempotency

Forward migration: `002_checkout_idempotency.sql`

This migration is non-destructive:

- adds an optional, 128-character idempotency key to sales;
- adds an optional creator and idempotency key to purchases;
- adds an optional 64-character canonical request hash to sales and purchases;
- creates partial unique indexes for replay protection.

Do not apply until the database target is verified as an isolated development
or test database. Existing sales and purchases remain valid with NULL keys.
The guarded `database/apply_development_migrations.py` helper applies only
migrations 002 and 003 to the explicitly configured local test database.

Rollback, only with explicit approval:

```sql
DROP INDEX IF EXISTS uq_sales_user_idempotency;
DROP INDEX IF EXISTS uq_purchases_user_idempotency;
ALTER TABLE sales DROP COLUMN IF EXISTS idempotency_key;
ALTER TABLE purchases DROP COLUMN IF EXISTS idempotency_key;
ALTER TABLE purchases DROP COLUMN IF EXISTS created_by_user_id;
```

## 003 - Seed batch ownership

Forward migration: `003_seed_batches.sql`

Creates `seed_batches` and `seed_batch_records` to track exact seed-created
records. Apply only to an isolated development/test database after explicit
approval. Rollback scripts should use `SEED_BATCH_ID` and must verify the
approved database identity before deleting mapped records.
