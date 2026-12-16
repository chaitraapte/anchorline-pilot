FROM python:3.11-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY migrations migrations
COPY static static
ENV APP_ENV=production DB_PATH=/data/anchorline.db
CMD ["sh","-c","uvicorn app.main:app_factory --factory --host 0.0.0.0 --port ${PORT:-8000}"]
