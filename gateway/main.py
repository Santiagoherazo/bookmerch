"""
API Gateway — BookMerch v36
Mejoras:
  - Rate limiting con Redis Sorted Sets (sliding window) — sobrevive reinicios
  - X-User-Id header propagado al backend
  - Timeouts diferenciados por ruta
"""

import os
import time
import logging
import httpx
import redis as redis_lib

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse, Response
from fastapi.middleware.cors import CORSMiddleware

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

BACKEND_URL              = os.getenv("BACKEND_URL", "http://backend:8000")
REDIS_URL                = os.getenv("REDIS_URL", "redis://redis:6379")
RATE_LIMIT_RPM           = int(os.getenv("RATE_LIMIT_RPM", "60"))
# MED-2 FIX: versión centralizada — sincronizar con backend/config.py APP_VERSION
APP_VERSION              = os.getenv("APP_VERSION", "48.0.0")
TIMEOUT_DEFAULT          = float(os.getenv("GATEWAY_TIMEOUT_DEFAULT",  "30"))
TIMEOUT_GENERATE         = float(os.getenv("GATEWAY_TIMEOUT_GENERATE", "1260"))
TIMEOUT_ANALYZE          = float(os.getenv("GATEWAY_TIMEOUT_ANALYZE",  "300"))
TIMEOUT_CATALOG          = float(os.getenv("GATEWAY_TIMEOUT_CATALOG",  "60"))
ALLOWED_ORIGINS          = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")

app = FastAPI(title="BookMerch Gateway", version=APP_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-User-Id"],
)

# ── Redis para rate limiting ───────────────────────────────────────────────

_redis: redis_lib.Redis | None = None

def get_redis() -> redis_lib.Redis | None:
    global _redis
    if _redis is not None:
        return _redis
    try:
        _redis = redis_lib.from_url(REDIS_URL, decode_responses=True,
                                    socket_connect_timeout=2, socket_timeout=2)
        _redis.ping()
        log.info("Gateway: Redis conectado para rate limiting")
        return _redis
    except Exception as e:
        log.warning(f"Gateway: Redis no disponible, rate limiting desactivado: {e}")
        return None


def _check_rate_limit(client_ip: str) -> bool:
    """
    Sliding window rate limit con Redis Sorted Sets.
    Clave: ratelimit:{ip}  Score: timestamp en ms  Member: timestamp único
    Ventana: 60 segundos
    Retorna True si OK, False si excedido.
    """
    r = get_redis()
    if r is None:
        return True  # sin Redis, pasar siempre

    key      = f"ratelimit:{client_ip}"
    now_ms   = int(time.time() * 1000)
    window   = 60_000  # 60 segundos en ms
    cutoff   = now_ms - window

    try:
        import uuid as _uuid
        # BUG-5 FIX: usar UUID como member para evitar colisión cuando dos requests
        # llegan en el mismo millisecond (zadd con mismo member sobreescribe el score
        # en vez de añadir una entrada nueva, bypasseando el rate limit).
        member = f"{now_ms}:{_uuid.uuid4().hex[:8]}"
        pipe = r.pipeline()
        pipe.zremrangebyscore(key, 0, cutoff)          # limpiar entradas viejas
        pipe.zadd(key, {member: now_ms})               # agregar request actual (member único)
        pipe.zcard(key)                                 # contar en ventana
        pipe.expire(key, 65)                            # TTL de seguridad
        results = pipe.execute()
        count = results[2]
        return count <= RATE_LIMIT_RPM
    except Exception:
        return True  # si falla Redis, pasar


def _get_timeout(path: str) -> float:
    if "/generate" in path:
        return TIMEOUT_GENERATE
    if "/analyze" in path and "more" not in path:
        return TIMEOUT_ANALYZE
    if "/upload" in path:
        return TIMEOUT_ANALYZE   # 300s — PDFs grandes pueden tardar en subirse
    if "/skills" in path or "/catalog" in path:
        return TIMEOUT_CATALOG
    return TIMEOUT_DEFAULT


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"])
async def proxy(path: str, request: Request):
    # Health del gateway — responde sin tocar el backend
    if path in ("health", ""):
        return JSONResponse({"status": "ok", "version": APP_VERSION})

    client_ip = _get_client_ip(request)

    # Rate limiting
    if not _check_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit excedido: máximo {RATE_LIMIT_RPM} requests/minuto"
        )

    # SSE: proxy con streaming
    # MED-5 FIX: el rate limit se aplica ANTES de este bloque (línea ~123).
    # IMPORTANTE: no reordenar este bloque por encima del check de rate limit —
    # las rutas SSE también deben estar sujetas a rate limiting.
    if path.endswith("/progress"):
        # rate limiting ya aplicado — continuar con proxy SSE sin timeout
        timeout = httpx.Timeout(None)  # sin timeout para SSE
        # FIX auth-SSE: reenviar el query string (?token=...) — antes se perdía
        # porque `path` solo captura la ruta, no los query params, y el access
        # token de EventSource viaja ahí (no puede ir en el header Authorization).
        qs = f"?{request.url.query}" if request.url.query else ""
        async def sse_proxy():
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "GET",
                    f"{BACKEND_URL}/{path}{qs}",
                    headers={k: v for k, v in request.headers.items() if k.lower() != "host"},
                ) as resp:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
        return StreamingResponse(sse_proxy(), media_type="text/event-stream",
                                  headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # Request body
    body = await request.body()

    timeout   = _get_timeout(path)
    url       = f"{BACKEND_URL}/{path}"
    params    = dict(request.query_params)
    headers   = {
        k: v for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length")
    }
    # NOTA: la identidad real del usuario ahora viaja en el header
    # Authorization (JWT), que se reenvía tal cual arriba sin tocar.
    # Antes acá se inyectaba X-User-Id = IP del cliente como "identidad" —
    # se quitó porque el backend nunca debe confiar en un header que
    # cualquiera puede falsificar; el JWT se verifica del lado del backend.
    headers["X-Client-IP"] = client_ip  # solo informativo/logging, no es identidad

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(
                method=request.method,
                url=url,
                content=body,
                headers=headers,
                params=params,
            )
        # FIX v38-MED: filtrar headers hop-by-hop que causan problemas de Content-Length
        # duplicado o exponen información de infraestructura interna.
        _HOP_BY_HOP = {
            "transfer-encoding", "connection", "keep-alive", "server",
            "proxy-authenticate", "proxy-authorization", "te", "trailers", "upgrade",
        }
        filtered_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in _HOP_BY_HOP
        }
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=filtered_headers,
            media_type=resp.headers.get("content-type"),
        )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=f"Backend timeout ({timeout}s)")
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="Backend no disponible")
    except Exception as e:
        log.error(f"Gateway error: {e}")
        raise HTTPException(status_code=502, detail="Error de gateway")
