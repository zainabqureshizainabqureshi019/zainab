# Isolated development sample data

The current inventory model is product-wide and has no `stores` table. This
seed does not invent store relationships.

## Database safety

The development seed accepts only PostgreSQL at `127.0.0.1:5432` with
database name `smart_inventory_dev`. It rejects URLs with query parameters or
fragments, including `hostaddr` overrides, and verifies the connected server's
actual database, loopback address, and port before any write. Do not copy
production or Neon connection strings into `TEST_DATABASE_URL`.

Before any writes, verify independently that the local `smart_inventory_dev`
database is disposable or backed up. Set all approval values in the same
PowerShell session:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:5432/smart_inventory_dev"
$env:ENVIRONMENT = "development"
$env:SMART_INVENTORY_ALLOW_TEST_DB_WRITE = "1"
$env:SMART_INVENTORY_APPROVED_TEST_DB_ID = "smart_inventory_dev"
```

Set the approved database identity only after confirming the result of
`SELECT current_database()` through a read-only connection to this local
database. The scripts compare this exact identity before writes.

## Prepare schema and migrations

Initialize the base tables in this isolated database using the project's base
schema. Then apply the two development migrations:

```powershell
py database\apply_development_migrations.py
```

The helper rechecks the local URL and database identity and refuses to proceed
unless the base `users`, `products`, `sales`, and `purchases` tables exist. It
applies migrations 002 and 003 transactionally. Review `database\migrations\`
before running it.

## Seed data

The base schema and development migrations `002_checkout_idempotency.sql` and
`003_seed_batches.sql` must already be present. The seed script does not apply
migrations. First run a no-connection plan check:

```powershell
python database\seed_development.py --dry-run
```

For an empty database, the plan is up to 10 categories, 8 suppliers, 30
customers, 3 demo users, 40 products, 40 inventory rows, 12 purchases with 72
purchase items, and 42 sales with 210 sale items. Product prices and
transactions are in PKR; sales span the last 37 days and purchases span the
last 48 days. Five products start below their reorder levels and four start
at the reorder threshold to make low-stock alerts visible.

The script reuses matching categories, suppliers, customers, products, and
demo users without updating them. Existing inventory quantities are not reset:
they serve as starting stock, while newly inserted purchase lines increase
quantities and newly inserted sale lines decrease them. Matching transactions
are skipped on reruns, so their stock movements are not applied again. Each
transaction has a stable key, and purchases also have stable sample notes, so
rerunning with the same batch ID will not add duplicate sample transactions.
Use the same `SEED_BATCH_ID` for every rerun of this sample.
For purchases, a matching sample note alone is never sufficient to skip a
transaction. The seed searches for the exact stable idempotency key regardless
of note or owner, then requires the exact note, owner, supplier, purchase date,
seed-batch ownership mappings, item mappings, items, and totals to match. The
expected purchase date is derived from the batch creation timestamp, so it
remains stable on reruns. Ambiguous or conflicting matches are rejected without
changing the existing purchase or creating a replacement.
Sales are searched by their exact stable key independently of owner. Before a
sale is skipped, the seed verifies its owner, customer, payment method,
seed-batch mappings, item mappings, line values, and totals. Ambiguous or
conflicting sales fail rather than creating a duplicate under another owner.

New demo users require separate passwords of at least 12 characters. Existing
users, passwords, and roles are never changed. To enter new demo passwords
without echoing them in the PowerShell console:

```powershell
function Set-SeedPassword($name, $prompt) {
    $secure = Read-Host $prompt -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        [Environment]::SetEnvironmentVariable(
            $name,
            [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer),
            "Process"
        )
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

$env:SEED_BATCH_ID = "pakistani-supermarket-sample-v2"
Set-SeedPassword "SEED_DEMO_ADMIN_PASSWORD" "New local demo admin password"
Set-SeedPassword "SEED_DEMO_MANAGER_PASSWORD" "New local demo manager password"
Set-SeedPassword "SEED_DEMO_CASHIER_PASSWORD" "New local demo cashier password"
python database\seed_development.py
```

## Validate and roll back

Validation is SELECT-only. It requires the same exact local URL, development
environment, approved database identity, write-approval setting, and fixed
`SEED_BATCH_ID` as the seed, then verifies `current_database()`, server address,
port, and PostgreSQL read-only transaction mode before checking records in the
`public` schema. The approval variable is required as a target-safety guard; the
validator does not write.

```powershell
py database\validate_seed.py
```

Rollback is optional and destructive. Do not enable it unless you explicitly
intend to remove this batch. It requires the same local-target checks and the
additional approval below:

```powershell
$env:SMART_INVENTORY_ALLOW_SEED_ROLLBACK = "1"
py database\rollback_seed.py
```

Validation reports exact record counts owned by `SEED_BATCH_ID` for every
supported table and checks batch ownership, missing records, transaction
totals, and inventory. Rollback verifies the exact batch identity, tracked
record mappings, seed data fingerprints, transaction contents, and external
references before deleting only exact tracked IDs in one transaction. It
refuses ambiguous ownership, missing or unsupported mappings, or batch-owned
entities referenced outside the batch. It also refuses if a tracked purchase
or sale changed inventory that was not created by this batch; it will not
silently remove transaction history while leaving pre-existing stock altered.
For tracked inventory, it derives the expected post-seed quantity from the
seeded product's original sample quantity and the batch-owned purchase and sale
items, then refuses if the current quantity or update timestamp differs. It
cannot establish an original quantity for inventory attached to a pre-existing
product, so it refuses that rollback rather than risk discarding later stock
changes.

Tracked demo users may be deleted only when their original password-hash
ownership snapshot is available and still matches. The current seed-batch
tracking schema does not store these hash snapshots; rollback therefore
refuses any batch containing tracked demo users. Do not remove that refusal or
manually treat the current hash as proof of the original value. All tracked
rows and their batch mappings are locked with `FOR UPDATE` before ownership
checks; locks remain held through deletion in the same transaction. Any
failed check or concurrent conflict aborts the transaction. Rollback does not
repair records or reset existing inventory.

`SEED_BATCH_ID` must remain set to the batch being validated or rolled back.
