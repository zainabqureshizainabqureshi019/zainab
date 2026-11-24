# Smart Inventory API

This FastAPI backend provides authentication, user management, products,
inventory, suppliers, customers, purchases, sales, categories, health checks,
and PostgreSQL connectivity for the existing Smart Inventory application.

The Streamlit frontend remains independently deployed and may continue to use
the existing database helpers while the backend integration is completed
module by module.

## Phase 2 foundation endpoints

- `GET /categories` and `GET /categories/` — paginated category search.
- `GET /categories/{category_id}` — category details.
- `POST /categories/` — create a category.
- `PUT /categories/{category_id}` — update a category.
- `DELETE /categories/{category_id}` — admin-only category deletion.

Existing collection endpoints accept `page` and `page_size` query parameters.
The default is page 1 with 50 records; `page_size` is limited to 100. Existing
list response shapes remain lists for backward compatibility.

The `DELETE /categories/{category_id}` operation uses the existing schema:
deleting a category sets referenced product `category_id` values to `NULL`
through `ON DELETE SET NULL`.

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
