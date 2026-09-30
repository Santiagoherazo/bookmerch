"""
API Gateway — BookMerch v36
Mejoras:
  - Rate limiting con Redis Sorted Sets (sliding window) — sobrevive reinicios
  - X-User-Id header propagado al backend
  - Timeouts diferenciados por ruta
"""

import os
import time
import secrets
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
# EJ-7 seguridad (mitigación ALTA aprobada): clave API compartida que el gateway
# exige en TODA request MUTANTE (POST/PUT/DELETE/PATCH) a /api/*. El frontend la
# adjunta en build time (VITE_API_KEY) vía el header X-Api-Key. Si la variable no
# está configurada, el gate queda DESACTIVADO (fail-open) — mismo patrón que el
# rate limiting — para que un despliegue sin configurar no rompa la app, pero con
# una advertencia clara en los logs.
GATEWAY_API_KEY           = os.getenv("GATEWAY_API_KEY", "")

# Métodos que MUTAN estado en el backend y fragmentos de lecturas costosas;
# OPTIONS (preflight CORS) siempre exento.
MUTATING_METHODS = {"POST", "PUT", "DELETE", "PATCH"}
RATE_LIMITED_READ_PATHS = ("/mockup", "/progress", "/generate", "/analyze")

app = FastAPI(title="BookMerch Gateway", version=APP_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    # EJ-7 seguridad: X-Api-Key debe aparecer en Allow-Headers para que el
    # preflight CORS del browser (OPTIONS) no bloquee los requests mutantes
    # con la clave. Si no está listada acá, el browser rechaza la request
    # aunque el gateway acepte el header.
    allow_headers=["Content-Type", "Authorization", "X-User-Id", "X-Api-Key"],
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


def _check_api_key(request: Request) -> bool:
    """
    EJ-7 seguridad: valida X-Api-Key contra GATEWAY_API_KEY usando comparación
    constante-tiempo. Retorna True si la request está autorizada.
    - Sin GATEWAY_API_KEY configurada → True (fail-open con advertencia en logs).
    - OPTIONS siempre pasa (CORS preflight).
    - Solo aplica a métodos mutantes sobre /api/*.
    """
    if not GATEWAY_API_KEY:
        log.warning("EJ-7: GATEWAY_API_KEY sin configurar — gate de mutantes DESACTIVADO (fail-open)")
        return True
    if request.method not in MUTATING_METHODS:
        return True
    if not request.url.path.startswith("/api/"):
        return True
    provided = request.headers.get("X-Api-Key", "")
    return secrets.compare_digest(provided, GATEWAY_API_KEY)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"])
async def proxy(path: str, request: Request):
    # Health del gateway — responde sin tocar el backend
    if path in ("health", ""):
        return JSONResponse({"status": "ok", "version": APP_VERSION})

    # EJ-7 seguridad: gate de mutantes (/api/* POST/PUT/DELETE/PATCH).
    # ANTES del rate limiting: un atacante sin key se descarta barato sin
    # consumir cuota del rate limit. GET/OPTIONS y health quedan públicos.
    if not _check_api_key(request):
        raise HTTPException(
            status_code=403,
            detail="No autorizado: se requiere header X-Api-Key válido para modificar recursos",
        )

    client_ip = _get_client_ip(request)

    # Rate limiting para mutaciones y lecturas costosas. Los GET baratos de
    # catálogo/panel pasan sin cuota, pero mockup y el SSE de progreso siguen
    # limitados aunque sean GET.
    rate_limited_read = request.method != "OPTIONS" and any(
        fragment in path for fragment in RATE_LIMITED_READ_PATHS
    )
    if (request.method in MUTATING_METHODS or rate_limited_read) and not _check_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit excedido: máximo {RATE_LIMIT_RPM} requests/minuto"
        )

    # SSE: proxy con streaming
    # MED-5 FIX: el rate limit se aplica ANTES de este bloque; progress es un
    # GET costoso y también queda sujeto a rate limiting.
    # F1: /live también es SSE (escena del diseño en vivo) y necesita el mismo
    # tratamiento — si no, el proxy bufferea el generator y la conexión cuelga.
    if path.endswith("/progress") or path.endswith("/live"):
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

    # Request body — con streaming, NO `await request.body()`.
    #
    # Eso leía el body entero a RAM y después lo pasaba como content=bytes, con
    # lo cual un upload de 250 MB ya son 250 MB de body + la copia que hace
    # httpx al reenviar. El gateway tiene 384 MB de límite, así que las subidas
    # grandes mataban el gateway y el browser veía "Empty reply from server" sin
    # ningún log del lado del servidor. Un body en chunks mantiene la RAM
    # plana, que es lo mismo que se persigue del lado del backend con el spool.
    body = request.stream()

    # FIX vXX-SKILLS-IMG: NO pasar content=request.stream() en GET.
    # Para un GET, request.stream() es un async generator vacío, y al pasarlo
    # como content=httpx envía la request al backend con Transfer-Encoding:
    # chunked. El backend (uvicorn) responde bien a eso cuando vienen de HTTP/1.1
    # directo, pero cuando reenvía desde el nginx del frontend (que habla HTTP/1.0)
    # la respuesta se corta a mitad del body: "peer closed connection without
    # sending complete message body (received N bytes, expected M)". Las imágenes
    # de estilos de /api/skills/styles/.../image/{side} daban 502 siempre de forma
    # reproducible en la vista "Aprender diseños", solo fallando tras nginx. Con
    # content=None en métodos sin body (GET/HEAD/OPTIONS) el corte desaparece.

    timeout   = _get_timeout(path)
    url       = f"{BACKEND_URL}/{path}"
    params    = dict(request.query_params)
    # content-length fuera a propósito: con un body en streaming no se conoce
    # el tamaño hasta el final, y mandarlo haría que httpx tenga que acumular el
    # stream entero. httpx pone Transfer-Encoding: chunked solo.
    headers   = {
        k: v for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length", "transfer-encoding")
    }
    # NOTA (corregido 2026-09-25): este comentario antes decía que "la identidad
    # real del usuario viaja en Authorization (JWT) y el JWT se verifica del lado
    # del backend". ESO ERA FALSO — no hay JWT en ninguna parte del repo: no hay
    # librería, ni emisión, ni verificación. Los únicos "Authorization: Bearer"
    # del proyecto son llamadas salientes a la API de Ollama. Lo único que hay es
    # una API key compartida (X-Api-Key) comparada con compare_digest, y para
    # efectos de identidad el gateway no autenticado a nadie.
    # El header Authorization se sigue reenviando tal cual porque es inocuo: el
    # backend tampoco lo interpreta. Si algún día hay usuarios reales, la auth
    # hay que construirla (no está a medio hacer).
    headers["X-Client-IP"] = client_ip  # solo informativo/logging, no es identidad

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(
                method=request.method,
                url=url,
                content=None if request.method == "GET" else body,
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
        # FIX EJ-6 D2: los redirects 3xx del backend (p.ej. /api/skills → 307 a
        # ".../api/skills/") filtraban el hostname interno "http://backend:8000"
        # porque Starlette construye el Location con el Host que recibe (el del
        # proxy, no el público). Equivalente a `proxy_redirect` de nginx: solo
        # reescribimos la cabecera Location de respuestas 3xx que apunten al
        # backend interno, hacia el origin público que el cliente ya usó.
        if resp.status_code in (301, 302, 303, 307, 308):
            _loc = resp.headers.get("location")
            if _loc and _loc.startswith(BACKEND_URL):
                # Location relativa (path completo): el browser la resuelve contra el
                # origin actual → conserva host+puerto+scheme y no filtra el hostname
                # interno (equivalente funcional a proxy_redirect de nginx).
                new_loc = _loc[len(BACKEND_URL):] or "/"
                for _k in [k for k in filtered_headers if k.lower() == "location"]:
                    del filtered_headers[_k]
                filtered_headers["Location"] = new_loc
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
        import traceback as _tb
        log.error(f"Gateway error: {e}\n{_tb.format_exc()}")
        raise HTTPException(status_code=502, detail="Error de gateway")
