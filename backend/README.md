# Smart Inventory API

This FastAPI backend provides authentication, user management, products,
inventory, suppliers, customers, purchases, sales, categories, health checks,
and PostgreSQL connectivity for the existing Smart Inventory application.

The primary frontend is the existing HTML, CSS, and vanilla JavaScript
application in `frontend/`, served by FastAPI at `/frontend/`. The Streamlit
application remains a separate fallback in `app.py`.

## Phase 2 foundation endpoints

- `GET /categories` and `GET /categories/` — paginated category search.
- `GET /categories/{category_id}` — category details.
- `POST /categories/` — create a category.
- `PUT /categories/{category_id}` — update a category.
- `DELETE /categories/{category_id}` — admin-only category deletion.

## Phase 2 atomic checkout endpoint

- `POST /sales/checkout` — atomically creates a complete sale.
- The request contains an optional `customer_id`, a supported `payment_method`,
  and a non-empty list of `product_id` and `quantity` items.
- Duplicate product IDs are aggregated.
- Unit prices are not accepted from the client; the backend uses
  `products.sale_price`.
- The existing `POST /sales/` and `POST /sales/items` endpoints remain
  available for backward compatibility.

## Business timezone

API database sessions use `Asia/Karachi`. Dashboard and date-based report
queries convert sale and purchase timestamps explicitly to that timezone before
date grouping or filtering. Stored PostgreSQL timestamps are not modified.

Existing collection endpoints accept `page` and `page_size` query parameters.
The default is page 1 with 50 records; `page_size` is limited to 100. Existing
list response shapes remain lists for backward compatibility.

The `DELETE /categories/{category_id}` operation uses the existing schema:
deleting a category sets referenced product `category_id` values to `NULL`
through `ON DELETE SET NULL`.

## Password changes and profit estimates

Any authenticated user can change their own password through
`POST /users/change-password`; the frontend exposes this control in the shared
sidebar. The current password is required, and the new password must be at
least 12 characters.

Dashboard and sales-report profit is an estimate based on each product's
current `cost_price`. The existing `sale_items` schema does not record the
cost at sale time, so historical estimates can change when product costs are
updated. Accurate historical profit requires a separately reviewed schema
change.

## Local setup (run from the project root)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env
```

Edit `backend/.env` with the rotated Neon connection string and set `CORS_ORIGINS=http://localhost:5173`. Do not share or commit this file.

Load the variables before starting the API. From the project root:

```powershell
python -c "from dotenv import load_dotenv; load_dotenv('backend/.env')"
```

For a persistent shell session, use:

```powershell
$env:DATABASE_URL = "YOUR_ROTATED_NEON_CONNECTION_STRING"
$env:CORS_ORIGINS = "http://localhost:5173"
uvicorn backend.main:app --reload
```

Open `http://127.0.0.1:8000/health`, `http://127.0.0.1:8000/health/database`, and `http://127.0.0.1:8000/docs`.

## Render settings (later)

- Root Directory: project root (where the `backend` folder lives)
- Build Command: `pip install -r backend/requirements.txt`
- Start Command: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- Environment Variables: `DATABASE_URL` and `CORS_ORIGINS` (set the deployed Vercel origin)

Do not deploy until the business endpoints, authentication, schema compatibility, and automated tests have been completed.
