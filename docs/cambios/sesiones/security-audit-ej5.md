# Auditoría de Seguridad — EJ-5 (revisión ligera, solo lectura)

- **Fecha:** 2026-09-20
- **Rol:** security (auditoría LIGERA — sin ediciones de código)
- **Alcance:** repo `/home/santiago/Proyectos/bookmerch` (FastAPI, gateway, gpu-worker, ComfyUI, MinIO, Ollama, Redis, docker-compose)
- **Método:** `git ls-files`/`grep` sobre el árbol trackeado, lectura estática de `docker-compose.yml`, `gateway/main.py`, `backend/main.py`, `backend/api/routers/designs.py`, `skills.py`, `jobs.py`, `backend/infrastructure/minio_storage.py`, `frontend_vue/nginx.conf`.

---

## Resumen ejecutivo

La **integración del secreto GEMINI_API_KEY está sanamente hecha**: solo vive en `.env` (gitignored), no está trackeado ni staged, y su único uso en compose es `${GEMINI_API_KEY}` sin valor literal. El árbol git NO contiene claves secretas.

El problema de fondo **no es la key de Gemini, es que la API entera no tiene autenticación** y el gateway se publica en `0.0.0.0:9000`:

1. **[Alta] Cero autenticación en toda la API** — el gateway dice que el JWT "se verifica del lado del backend" pero no existe tal verificación en ninguna parte. Cualquier POST público puede disparar generación GPU, finetune, aprobar diseños, borrar datos.
2. **[Alta] `/outputs/` servido estático y sin auth** — el mount de StaticFiles (`backend/main.py:96`) expone TODA la cartera generada (imágenes, SVGs, PDFs de catálogo marcados "CONFIDENCIAL") sin whitelist ni autorización, alcanzable vía gateway `:9000/outputs/...` y frontend `:3000/outputs/...`.
3. **[Media] Credenciales por defecto conocidas en compose** — MinIO y Postgres caen a defaults triviales (`bookmerch`/`bookmerch123`) si `.env` no define la variable; CORS permissivo `*` añadido por nginx en `/api/`; version leak en `/health`.

MinIO **no** tiene buckets públicos y las URLs no son presigned — bien. Los path-traversal intentados en `/api/designs/file` están bien bloqueados (whitelist + `resolve()`) — bien.

---

## 1. Gestión del secreto GEMINI_API_KEY — ✅ CORRECTO

| Check | Resultado | Evidencia |
|---|---|---|
| `.env` trackeado | NO | `git ls-files \| grep -iE 'env'` → solo `.env.example` y `backend/alembic/env.py` |
| `.env` staged | NO | `git status` → (no staged); `git diff --cached --name-only` vacío |
| `.env` ignorado | SÍ | `git check-ignore -v .env` → `.gitignore:2:.env .env` |
| Key literal en árbol | NO | `git ls-files \| grep -rE 'AIza\|GEMINI_API_KEY=.*[A-Za-z0-9]\|sk-...'` → 0 coincidencias |
| Compose sin literal | SÍ | `docker-compose.yml:307` y `:394` → `GEMINI_API_KEY: ${GEMINI_API_KEY}` (sin default) |
| `.env.example` | SÍ (vacío) | `GEMINI_API_KEY=` sin valor, comentado como "opcional — sin key el sistema funciona igual" |

**Recomendación:** ninguna. Mantener el patrón: no dar default a `GEMINI_API_KEY` (recordar que otros secretos SÍ tienen defaults — ver §3).

---

## 2. Hallazgos altos

### H-1 [ALTA] La API no tiene autenticación; gateway expuesto en 0.0.0.0:9000

**Evidencia:**
- `gateway/main.py:32-40` — CORS pero sin auth; `:114-118` el proxy reenvía todo path al backend.
- El comentario de `gateway/main.py:162-166` asume "el JWT se verifica del lado del backend" — **no existe esa verificación**: `grep -rn "Authorization\|get_current\|HTTPBearer\|OAuth2" backend/` → 0 usos; todos los routers se incluyen sin dependencia de auth (`backend/main.py:121-129`).
- Endpoints mutantes/borrado/ganancia computacional sin auth:
  - `designs.py:134` `POST /api/designs/generate` (dispara GPU), `:316` `POST /{id}/approve` (procesa rembg + aprueba), `:484` `POST /catalog`, `:662` `DELETE /{design_id}` (borra archivos).
  - `skills.py:180` `POST /learn-style`, `:110/:123/:133` trends CRUD, `:744` `POST /gemini/finetune/run` (entrena modelo en Ollama), `:773` `POST /gemini/finetune/activate`.
  - `jobs.py:29` `POST /vram/clear-queue`, `:98` `POST /llm/mode`, `books.py:76` `POST /upload`, `:159` `POST /{book_id}/analyze`.
- Exposición: `docker-compose.yml:432-433` → `"9000:9000"` (todas las interfaces), igual `:472-473` frontend `"3000:80"`.

**Impacto:** cualquiera que alcance `:9000` puede saturar la GPU con generaciones, disparar entrenamientos finetune, aprobar un diseño ajeno como "done" (afecta el estado del catálogo "CONFIDENCIAL" que se entrega al cliente) y borrar diseños. La mitigación parcial (`SET NX` de generación única en `designs.py:63`) solo limita las generaciones concurrentes, no el resto.

**Recomendación (pragmática, sin bloqueo):**
1. Si el servicio es local/uso privado: cambiar binds a `127.0.0.1:9000:9000` y `127.0.0.1:3000:80` (mismo patrón ya usado para MinIO/Ollama/ComfyUI) — cero cambios de código.
2. Añadir un interceptor mínimo en el gateway que exija un `X-Api-Key` o token para rutas mutantes (`POST/DELETE`), con valor en `.env`. No requiere sistema de usuarios.

### H-2 [ALTA] `/outputs/` montado como StaticFiles público — cartera y PDFs "CONFIDENCIAL" sin auth ni whitelist

**Evidencia:**
- `backend/main.py:96` → `app.mount("/outputs", StaticFiles(directory=settings.outputs_dir))`. StaticFiles sirve **cualquier** archivo del dir sin extensión whitelist ni autenticación (los checks de `designs.py` NO aplican a este mount).
- Alcanzable por fuera: gateway proxea todo `/{path:path}` a backend (`gateway/main.py:114`) y está en `0.0.0.0:9000`; el frontend proxea explícitamente `/outputs/` → gateway (`frontend_vue/nginx.conf:32-35`).
- Los PDFs de catálogo se etiquetan a sí mismos "CONFIDENCIAL — solo para presentación al cliente" (`designs.py:571`).

**Impacto:** fuga de toda la cartera generada (imágenes, SVGs de serigrafía, tech packs) y de los catálogos del cliente, sin necesidad de conocer IDs.

**Recomendación:** servir los archivos SOLO a través de `designs.py:/file` (que ya tiene whitelist y control de path en `designs.py:280-288`) y eliminar el mount de StaticFiles, o al menos restringir el mount con una dependencia. Combinar con el bind a localhost de H-1.

---

## 3. Hallazgos medios

### M-1 [MEDIA] Credenciales por defecto conocidas en docker-compose

**Evidencia:**
- MinIO: `docker-compose.yml:27-28` → `MINIO_ROOT_PASSWORD: ${MINIO_SECRET_KEY:-bookmerch123}`; defaults repetidos en `:318-319` y `:389-390` y en `backend/infrastructure/minio_storage.py:16-17`.
- Postgres: `docker-compose.yml:76` → `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-bookmerch}` (igual al username, ver comentario "SEG-2 FIX").
- Bench: `.env.example:41` lo recomienda (`openssl rand`). `.env` existe (6.4 KB, gitignored) — verificar en deploy que las variables están seteadas y distintas del default.

**Impacto:** si en un host se despliega sin `.env`, las credenciales de MinIO/Postgres son públicas de facto. MinIO está en `127.0.0.1` (bajo riesgo directo), pero el backend las usa para operaciones.

**Recomendación:** no dar defaults conocidos a MINIO_SECRET_KEY/POSTGRES_PASSWORD (dejar en blanco y fallar si falta), o al menos generar y documentar valores en el deploy. No bloqueante.

### M-2 [MEDIA] CORS permissivo `*` desde nginx en `/api/`

**Evidencia:**
- `frontend_vue/nginx.conf:27` → `add_header Access-Control-Allow-Origin "*" always;` en el bloque proxy de `/api/`.
- El gateway y backend sí usan lista cerrada (`gateway/main.py:31-37`, `docker-compose.yml:448`), por lo que el `*` solo aplica a las respuestas reenviadas por el nginx del frontend.

**Impacto:** un sitio malicioso puede leer respuestas de la API desde el browser cuando el usuario está en `:3000`. Dado que no hay auth (H-1), hoy no agrega fuga adicional, pero impide aplicar headers seguros después.

**Recomendación:** eliminar el `*` (o alinearlo en `Access-Control-Allow-Origin $http_origin` + `Vary: Origin`). Baja prioridad, no bloqueante.

### M-3 [MEDIA] Exposición de versión y ausencia de headers de seguridad

**Evidencia:**
- `gateway/main.py:26,118` y `backend/main.py:234,240` → `/health` responde `{"version": "48.0.0"}` (y FastAPI expone `title`/`version` en `/docs`).
- `frontend_vue/nginx.conf` → sin `Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Strict-Transport-Security`.
- Gateway: no es servidor web de contenido, pero igual no setea security headers.

**Recomendación:** no exponer versión en `/health` (o quitar el campo) y añadir `add_header` mínimos en nginx. Baja prioridad.

### M-4 [MEDIA] Rate limiting desactivable (fail-open)

**Evidencia:**
- `gateway/main.py:69-70` → sin Redis, "pasar siempre"; `:91-92` → excepción de Redis también pasa. `docker-compose.yml:384` usa Redis de la red interna, pero si ese servicio cae o el pool se satura (timeouts de 2s), el límite de 60 RPM (`:443`) desaparece.

**Recomendación:** respaldar el rate limit con un fallback por memoria mínima (p.ej. contador en ventana de tiempo con dict local) o aceptar el riesgo documentado dado el alcance local. Baja prioridad.

### M-5 [MEDIA] Montaje de `/var/run/docker.sock` en gpu-worker

**Evidencia:**
- `docker-compose.yml:296` → `- /var/run/docker.sock:/var/run/docker.sock` (para reiniciar ComfyUI vía Docker API).

**Impacto:** si un attacker logra RCE en el backend/worker (posible vía H-1 + endpoints que procesan PDFs/archivos), compromete el host entero. Con binds a localhost y autenticación (H-1) el riesgo baja sustancialmente.

**Recomendación:** documentarlo como riesgo aceptado o restringir al mínimo posible. Es un tradeoff de diseño legítimo (ref. comentario "OPT-V2 (auditoría)").

---

## 4. MinIO — ✅ CORRECTO

**Evidencia de que es seguro:**
- Bucket **no público**: `backend/infrastructure/minio_storage.py:35-36` — "ya NO aplica política pública de lectura — las imágenes se sirven a través del backend"; `get_public_url` no tiene callers (`:37`).
- Acceso solo vía API interna (cliente MinIO con credenciales), nunca por URL directa.
- Bind `127.0.0.1:9002/9003` (`docker-compose.yml:22-23`) — consola y S3 solo localhost.
- `ensure_bucket()` (`minio_storage.py:42-45`) crea el bucket sin política pública.

**Nota de conservación:** los objetos `style_references/<style_id>/*` (upload en `minio_storage.py:80`) son el único contenido que se escribe en MinIO y **NO se deben borrar** — si se vacía el bucket se pierden las referencias de estilo aprendidas. La única operación de borrado es por style (delete_style_images, `:110`), que solo elimina el prefijo de un style concreto.

---

## 5. Riesgos menores / checklist

| Item | Estado | Nota |
|---|---|---|
| `.env.example` | ✅ | Secretos en blanco, con instrucciones de generación |
| Path traversal `/api/designs/file/<path>` | ✅ | Whitelist `.svg/.png/.pdf` (`designs.py:280-283`) + `resolve()` dentro de outputs (`:285-288`) |
| `/api/designs/{id}/image` y `/image/back` | ✅ | `resolve()` + check de prefijo (`designs.py:446-448, 467-469`) |
| `/api/designs/catalog/<filename>` | ✅ | Requiere `catalog_*.pdf` (`designs.py:254-255`) + check de path (`:259-261`) |
| `/outputs/` mount | ❌ | Ver H-2 (sin los checks anteriores) |
| Ollama/ComfyUI | ✅ | Solo `127.0.0.1:11434` y `127.0.0.1:8188` (`compose:97-98, 135-136`); `WEB_ENABLE_AUTH=false` pero no accesible desde la red |
| Redis | ✅ | Sin password (`compose:49`) pero sin bind a host (solo red interna) |
| package-lock frontend | ⚠️ | `frontend_vue/package-lock.json` y `docs/package-lock.json` presentes — **no** se ejecutó `npm audit` (sin instalar nada); ejecutarlo en el próximo pipeline |
| Version leak | ⚠️ | `version: "48.0.0"` en `/health` y en el título de FastAPI (M-3) |
| Security headers (CSP/X-Frame) | ⚠️ | Ausentes en nginx (M-3) |

---

## Priorización sugerida (orden de trabajo)

1. **H-1** — binds a `127.0.0.1` del gateway/frontend **y/o** token mínimo para rutas mutantes. (Horas, sin bloqueo de features.)
2. **H-2** — eliminar/restringir el mount `/outputs` y servir solo vía `designs.py:/file`. (Con H-1 quizá alcanza dejar ambos en localhost; si el gateway queda expuesto, es bloqueante.)
3. **M-1** — quitar defaults conocidos de MinIO/Postgres en compose. (5 min.)
4. Resto (M-2…M-5, npm audit, headers) — backlog, no bloqueante.