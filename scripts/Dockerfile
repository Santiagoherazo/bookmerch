FROM python:3.11-slim

RUN pip install --no-cache-dir redis requests huggingface_hub

WORKDIR /scripts

# Logger centralizado + script principal
COPY bm_logger.py .
COPY download_models.py .

# Directorio de logs (también montado como volumen en docker-compose)
RUN mkdir -p /logs

# PYTHONUNBUFFERED=1 asegura que los prints llegan a docker logs sin buffering
ENV PYTHONUNBUFFERED=1

CMD ["python", "download_models.py"]
