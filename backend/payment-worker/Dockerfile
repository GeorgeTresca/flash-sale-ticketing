FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
WORKDIR /app

COPY backend/payment-worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/common ./common
COPY backend/payment-worker/main.py .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]