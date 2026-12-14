FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000 8501

CMD ["sh", "-c", "if [ \"${STREAMLIT_FALLBACK:-0}\" = \"1\" ]; then exec streamlit run app.py --server.address=0.0.0.0 --server.port=${PORT:-8501} --server.headless=true; else exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}; fi"]
