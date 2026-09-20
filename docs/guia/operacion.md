---
title: Operación diaria
description: Comandos y procedimientos habituales para operar el stack de BookMerch
---

# Operación diaria

## Docker en WSL2 (requiere sudo)

El daemon de Docker corre en WSL2 y los comandos requieren permisos de root.
Patrón de uso:

```bash
echo '<password root del usuario>' | sudo -S docker compose ps
echo '<password root del usuario>' | sudo -S docker compose logs -f backend
```

Comandos frecuentes:

```bash
# Estado del stack
sudo docker compose ps

# Levantar todo / bajar sin borrar datos
# (usar ./detect_gpu.sh para arranque con detección de GPU)
./detect_gpu.sh up
./detect_gpu.sh down

# Reiniciar un servicio
sudo docker compose restart backend

# Recriar un servicio con su config nueva (sin tocar el resto)
sudo docker compose up -d --force-recreate --no-deps <servicio>
```

## Redis no persiste estado

Redis corre con `--save ""` (efímero, solo coordinación). Al reiniciar el
daemon o la máquina se pierden los flags de coordinación, en particular
`setup:ready`.

**Síntoma**: `/api/jobs/setup/status` vuelve a `ready:false` aunque los
modelos sigan en disco.

**Solución**: republicar el estado con el descargador (re-verifica los
modelos y vuelve a publicar `ready:true`):

```bash
sudo docker compose up -d --force-recreate --no-deps model-downloader
```

Verificar: `curl -s http://localhost:9000/api/jobs/setup/status`
→ `{"ready":true,"phase":"complete"}`.

## El backend está bind-mounteado

El código del backend se monta como volumen (bind-mount): **editar un archivo
no reinicia el proceso**. Tras modificar código hay que reiniciar el
contenedor para que uvicorn lo tome:

```bash
sudo docker compose restart backend
```

> Nota: el backend corre con `uvicorn --workers 2`. Cualquier estado en
> memoria (como `_style_db`) se duplica por worker; los cambios deben ser
> seguros ante escrituras concurrentes (ver el fix de
> `_save_index` read-modify-write).

## Health checks

| Endpoint | Qué comprueba |
|---|---|
| `GET /health` | Liveness + versión |
| `GET /health/deep` | Redis, Postgres, MinIO → `ok` / `degraded` |
| `GET /api/health/ollama` | Models de Ollama cargados |
| `GET /api/health/comfyui` | Filas restantes en la cola de ComfyUI |
| `GET /api/health/worker` | Heartbeat + jobs pendientes/procesando |
| `GET /api/jobs/setup/status` | Estado del setup de modelos |
| `GET /api/jobs/llm/mode` | Modo LLM actual (`local` / `remote`) |

## Logs

Se escriben en `./logs/` (bind-mount compartido):

- `bookmerch_<servicio>.log` — log rotado (10 MB × 5).
- `bookmerch_<servicio>.errors.log` — solo errores.

Acceso: `./logs.sh` (menú interactivo), `docker compose logs -f <svc>`, o los
endpoints `GET /api/logs/{service}` y `GET /api/logs/{service}/errors`.

## Topología de red (ports internos)

| Servicio | Dónde escucha | Quién lo consume |
|---|---|---|
| FastAPI | interno `backend:8000` (expuesto por gateway) | frontend |
| Gateway | `:9000` | clientes / nginx |
| PostgreSQL | interno `postgres:5432` | backend, worker, orquestador |
| Redis | interno `redis:6379` | cola, locks, heartbeat, llm_mode, rate-limit |
| Ollama | `127.0.0.1:11434` (solo host) | backend y orquestador |
| ComfyUI | `127.0.0.1:8188` (solo host) | backend y orquestador |
| MinIO | `:9000/:9002` S3, `:9003` consola | style references (opcional) |

## Troubleshooting rápido

| Síntoma | Causa probable | Acción |
|---|---|---|
| `/api/jobs/setup/status` en `ready:false` | Redis perdió estado | `up -d --force-recreate --no-deps model-downloader` |
| Worker en loop reiniciando | Descargas HF anónimas rate-limited | Poner `HF_TOKEN` en `.env` |
| OOM / host colgado tras generación | RAM caché de ComfyUI | El worker reinicia ComfyUI tras cada job (docker.sock) |
| Migración no aplicada | DB creada sin Alembic | `alembic stamp head` (fallback ya automático) |
| Imágenes de Skills no cargan | MinIO caído | No crítico; consola en `:9003` |
| LLM remoto devuelve 401 | Token placeholder | Rotar `OLLAMA_REMOTE_TOKEN` |
| `repository does not exist` al pull de MinIO | Rate-limit Docker Hub | Se usa `quay.io/minio/minio` (ya configurado) |

## Regla de oro: secretos

`.env` nunca se sube al repo (está en `.gitignore`). Antes de exponer el
servicio a producción hay que **rotar** `OLLAMA_REMOTE_TOKEN`,
`MINIO_SECRET_KEY` y `POSTGRES_PASSWORD`. Detalle en [Despliegue](/guia/despliegue).