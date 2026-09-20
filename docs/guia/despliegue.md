---
title: Despliegue
description: Despliegue, migraciones, seguridad, backups y troubleshooting
---

# BookMerch — Guía de Despliegue

## 1. Requisitos

- **Hardware mínimo recomendado**: GPU NVIDIA con 6 GB VRAM (validado en
  RTX 4050), 16 GB RAM, ~15 GB de disco para modelos.
- **Software**: Docker con soporte Docker Compose v2 y NVIDIA Container
  Toolkit (para GPU).
- **CPU-only**: se puede forzar con `GPU_MODE=cpu` (más lento).

## 2. Puesta en marcha

```bash
# 1. Configurar el entorno
cp .env.example .env
#    → completar secretos (ver §5)

# 2. Autodetección de GPU e inicio
./detect_gpu.sh up        # auto
GPU_MODE=cpu ./detect_gpu.sh up   # forzar CPU

# 3. Estado
./logs.sh                 # menú de logs
docker compose ps
```

| Servicio | URL |
|---|---|
| Frontend | http://localhost:3000 |
| API docs (Swagger) | http://localhost:8000/docs |
| ComfyUI | http://localhost:8188 |
| MinIO consola | http://localhost:9003 (bookmerch / `MINIO_SECRET_KEY`) |

## 3. Ciclo de vida

```bash
./build.sh                # build completo + up -d
./detect_gpu.sh up        # levantar el stack
./detect_gpu.sh down      # bajar (sin borrar datos)
./logs.sh                 # ver logs interactivos
docker compose logs -f <servicio>
```

Datos persistentes: volúmenes Docker (`postgres_data`, `redis_data`,
`ollama_data`, `minio_data`) más bind-mounts `./outputs`, `./uploads`,
`./models`, `./logs`.

## 4. Migraciones de base de datos

| Situación | Comportamiento |
|---|---|
| Base nueva | `alembic upgrade head` (aplicado por el Dockerfile/command del backend) |
| Base pre-existente creada con `create_all` | fallback a `alembic stamp head` |

Forzar manualmente:
```bash
docker compose exec backend alembic upgrade head
docker compose exec backend alembic current
```

## 5. Seguridad — obligatorio antes de producción

Estas credenciales **deben rotarse** en `.env` antes de exponer el servicio:

| Variable | Generar con | Nota |
|---|---|---|
| `OLLAMA_REMOTE_TOKEN` | `openssl rand -hex 32` | Si se deja el placeholder, el LLM remoto responde 401 |
| `MINIO_SECRET_KEY` | `openssl rand -base64 32` | Credencial débil `bookmerch123` = comprometible de inmediato |
| `POSTGRES_PASSWORD` | `openssl rand -base64 24` | También actualizar `POSTGRES_URL` en `.env` y el default del compose |
| `HF_TOKEN` | token de HuggingFace | Evita rate-limit de descargas anónimas |

Puntos ya reforzados:
- Ollama y ComfyUI escuchan **solo en `127.0.0.1`** del host (no expuestos a la red).
- MinIO expuesto solo en `127.0.0.1`.
- CORS restringido por `ALLOWED_ORIGINS`.
- Redis con `--save "" --appendonly no` (efímero, solo coordinación).
- `.env` nunca se sube al repositorio (ver `.gitignore`; se provee `.env.example`).

## 6. Backup y restauración del conocimiento

El "saber" de BookMerch (estilos aprendidos, tendencias, imágenes de
referencia en MinIO) se respalda automáticamente en cada `start.sh` vía
`knowledge_sync.py`, conservando los últimos `BM_BACKUP_KEEP` (20).

```bash
# Manual
docker compose exec backend python knowledge_sync.py backup
# O desde la UI: endpoints /api/knowledge/*
```

Restaurar: `docker compose exec backend python knowledge_sync.py restore <file>`.

## 7. Monitoreo

- `/health` y `/health/deep` (redis/postgres/minio).
- `/api/health/worker` → número de jobs pendientes/procesando.
- Logs por servicio: `bookmerch_<svc>.log` + `bookmerch_<svc>.errors.log`
  (rotación 10 MB × 5) en `./logs/`.

## 8. Solución de problemas frecuente

| Síntoma | Causa probable | Acción |
|---|---|---|
| Worker en loop reiniciando | Descargas HF anónimas rate-limited | Poner `HF_TOKEN` en `.env` |
| OOM / host colgado tras generación | RAM caché de ComfyUI | El worker ya reinicia ComfyUI al finalizar cada job (docker.sock) |
| Migración no aplicada | DB creada sin Alembic | `alembic stamp head` (fallback ya automático) |
| Imágenes de Skills no cargan | MinIO caído | No crítico; consola en `:9003` |
| LLM remoto 401 | Token placeholder | Rotar `OLLAMA_REMOTE_TOKEN` |
| `repository does not exist` al pull de MinIO | Rate-limit Docker Hub | Se usa `quay.io/minio/minio` (ya configurado) |