# Presentation demo data setup

This branch adds an idempotent SQL seed and a manually triggered GitHub Actions workflow.

## What it adds

- 4 fictional suppliers (the existing supplier is preserved)
- 12 fictional customers (existing customers are preserved)
- 17 supermarket products with stable `DEMO-...` SKUs
- Inventory rows for demo products and the existing Tea product only when a row is missing

It does not delete or overwrite existing users, sales, purchases, or existing inventory quantities. It does not create demo sales or purchases.

## One-time secure setup

1. In GitHub, open **Settings → Secrets and variables → Actions**.
2. Add a repository secret named `NEON_DATABASE_URL`.
3. Paste the Neon PostgreSQL connection string into the secret value. Never put it in a file, issue, chat, or commit.
4. Use a Neon development branch or backup before running against the main database.

## Run from a phone

1. Open the repository's **Actions** tab.
2. Select **Populate demo master data**.
3. Tap **Run workflow**.
4. Confirm the branch is `demo/presentation-ready-data`.
5. Enter exactly `YES` in the confirmation field and run the workflow.
6. Open the run and check that every step is green.

The workflow stops if the secret is missing or SQL reports an error. The SQL is wrapped in a transaction and can safely be re-run because it uses stable SKUs and checks existing supplier/customer records.

## Important limitation

This workflow only creates master data and missing opening-stock rows. It does not invent purchase or sales history or change existing stock. Add transaction demo data only after reviewing the live Neon rows and confirming the app's checkout behavior.
