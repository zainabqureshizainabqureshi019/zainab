# Deployment preparation

## FastAPI primary application

The existing FastAPI application serves the HTML frontend at `/frontend/` and
the REST API at `/`.

Example local command:

```powershell
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Environment variables:

- `DATABASE_URL`
- `JWT_SECRET_KEY`
- `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`
- `CORS_ORIGINS`
- `ENVIRONMENT`
- optional `JWT_ISSUER`
- optional `JWT_AUDIENCE`

Set `CORS_ORIGINS` to exact HTTPS frontend origins. Do not use wildcard origins.
Set `ENVIRONMENT=production` and provide explicit CORS and JWT configuration.
The FastAPI process itself serves HTTP and does not enforce HTTPS redirects.
Production traffic must terminate TLS at a trusted reverse proxy or platform
edge, with only the HTTPS origin exposed to users.

## Streamlit fallback

The Docker image runs FastAPI by default. Set `STREAMLIT_FALLBACK=1` to run
Streamlit instead. This preserves the existing fallback without removing its
files or replacing FastAPI locally.

Example fallback command:

```text
streamlit run app.py --server.address=0.0.0.0 --server.port=8501
```

## Browser and static hosting

No browser testing framework is configured in this repository. No deployment or
public hosting configuration is changed automatically.
