# BookMerch v36 — Mejoras Arquitectónicas

## Qué cambió y por qué

### 1. PostgreSQL como base de datos principal
**Antes:** `Book` y `Design` vivían en Redis como JSON serializado a mano. Si Redis se reiniciaba sin persistencia, todo se perdía. No había queries reales (solo `GET` por clave).

**Ahora:** PostgreSQL 16 con SQLAlchemy async + asyncpg. Redis queda SOLO para:
- Cola de jobs GPU (`gpu:queue`)
- Estado de GPU (`gpu:owner`, `gpu:status`)
- Setup state
- Config LLM dinámica
- Heartbeat del worker
- Rate limiting del gateway

Archivos nuevos:
- `backend/infrastructure/postgres/__init__.py` — repositorios async
- `backend/alembic/` — migraciones de schema

### 2. Caché de análisis por SHA-256
**Antes:** El mismo PDF analizado dos veces = dos llamadas a Ollama (5-15s cada una).

**Ahora:** `AnalysisCacheRepository` guarda el análisis indexado por hash SHA-256 del PDF. Segunda subida del mismo libro = instantánea.

### 3. Rate limiting con Redis Sorted Sets (sliding window)
**Antes:** Dict en memoria del proceso del gateway. Se reseteaba con cada deploy.

**Ahora:** `zremrangebyscore / zadd / zcard` con ventana deslizante de 60s. Sobrevive reinicios y funciona con múltiples instancias del gateway.

### 4. SSE — progreso en tiempo real
**Antes:** El frontend hacía polling `GET /api/designs/{id}` cada N segundos durante 20-30s de generación.

**Ahora:** `GET /api/designs/{design_id}/progress` devuelve `text/event-stream`. El backend empuja el progreso en tiempo real. El gateway lo proxea con streaming.

### 5. Containers separados: WebContainer vs WorkerContainer
**Antes:** El mismo `Container` instanciaba TODOS los adaptadores (ComfyUI, Ollama, Redis, MinIO, storage). El backend HTTP instanciaba ComfyUI aunque nunca lo usara directamente.

**Ahora:**
- `WebContainer` — solo lo que necesita el backend HTTP
- `WorkerContainer` — solo lo que necesita el GPU Worker
- Mismo Redis, mismos repositorios Postgres, adaptadores solo donde se usan

### 6. Job recovery al arranque del worker
**Antes:** Si el worker moría en mitad de un job, ese job quedaba en estado `queued` para siempre (no había mecanismo de recuperación).

**Ahora:** Al arrancar, el worker comprueba la lista `bookmerch:jobs:processing`. Si hay jobs huérfanos (crash anterior), los reencola automáticamente.

### 7. CORS restringido
**Antes:** `allow_origins=["*"]` — cualquiera podía hacer requests.

**Ahora:** Configurable por ENV `ALLOWED_ORIGINS`. Default: `http://localhost:3000,http://localhost:9000`.

---

## Cómo arrancar

```bash
docker compose up -d
```

PostgreSQL se inicializa automáticamente en el startup de FastAPI (`create_tables()`).
Para producción, usar Alembic:
```bash
docker compose exec backend alembic upgrade head
```

## Variables de entorno nuevas

| Variable | Default | Descripción |
|---|---|---|
| `POSTGRES_URL` | `postgresql://bookmerch:bookmerch@postgres:5432/bookmerch` | URL de PostgreSQL |
| `ALLOWED_ORIGINS` | `http://localhost:3000,...` | CORS origins permitidos |

## Lo que NO cambió
- El dominio hexagonal (`core/domain/entities.py`) — sin tocar
- Los puertos abstractos (`core/ports/__init__.py`) — sin tocar
- Los casos de uso (`core/use_cases/`) — sin tocar
- Los adaptadores Ollama y ComfyUI — sin tocar
- El frontend Flutter — sin tocar
- El flujo de jobs GPU — sin tocar (solo se cambió el import del container)
