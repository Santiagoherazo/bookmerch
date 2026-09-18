FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Logger centralizado (compartido con el worker)
COPY bm_logger.py .
COPY . .

# Directorio de logs (también montado como volumen)
RUN mkdir -p /logs

# Sin buffering para que docker logs muestre todo en tiempo real
ENV PYTHONUNBUFFERED=1

EXPOSE 8000
CMD alembic upgrade head && uvicorn main:app --host 0.0.0.0 --port 8000
