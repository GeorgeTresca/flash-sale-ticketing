FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY backend/notification-service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/common ./common
COPY backend/notification-service/main.py .

EXPOSE 8000
CMD ["uvicorn", "main:asgi_app", "--host", "0.0.0.0", "--port", "8000"]