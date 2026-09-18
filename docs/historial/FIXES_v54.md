# BookMerch v54 — Fixes integrados

Incluye el **crashfix previo** (ComfyUI RTX 4050) + tres fixes nuevos.

---

## Fix A — Sesión de generación (FIX-SESSION)

### Problema
Al hacer timeout en el cliente (8 min de polling = 120 ticks × 4s), el proceso en el
worker seguía corriendo en ComfyUI. Al presionar "Generar" de nuevo, el nuevo job
entraba a la cola pero el worker terminaba la imagen **anterior** primero, asociándola
al nuevo `design_id`. Resultado: imagen equivocada o corrupción de resultados.

### Solución
**Backend — `backend/api/routers/designs.py`**
- Al recibir `POST /api/designs/generate`, verifica la clave Redis
  `bookmerch:generation:active_design_id`.
- Si existe un design activo que aún no es `done/error`, devuelve **HTTP 409**
  con `{"code": "GENERATION_IN_PROGRESS", "design_id": "..."}`.
- Auto-limpia sesiones huérfanas (worker reiniciado, crash) consultando el estado
  en BD antes de rechazar.
- Nuevos endpoints:
  - `GET  /api/designs/generation/session` — consultar sesión activa
  - `DELETE /api/designs/generation/session` — liberar manualmente

**Backend — `backend/worker/gpu_worker.py`**
- En el bloque `finally` de `handle_generate`, borra la clave Redis de sesión
  cuando el job termina (tanto en éxito como en error o crash).
- TTL de la clave: 25 min (mayor que el deadline de ComfyUI de 20 min), como
  fallback por si el worker muere sin ejecutar el `finally`.

**Flutter — `lib/services/api_service.dart`**
- Clase `GenerationInProgressException` tipada con `activeDesignId`.
- `generateDesign()` captura el 409 y lanza `GenerationInProgressException`
  en lugar de un `Exception` genérico.
- Métodos `clearGenerationSession()` y `getActiveGenerationSession()`.

**Flutter — `lib/screens/generate_screen.dart`**
- `_generate()` captura `GenerationInProgressException` y muestra mensaje claro
  al usuario con el ID del job activo.
- `_startPolling()` al hacer timeout (ticks > 120) llama
  `api.clearGenerationSession()` para liberar la sesión inmediatamente.

---

## Fix B — Galería: imágenes no cargan (FIX-GALLERY)

### Problema
`CachedNetworkImage` recibía URLs relativas (`/api/designs/{id}/image`) porque
`designImageUrl()` usaba `_base`, que en web es `''` (string vacío, para que los
fetch XHR sean relativos al origen). `CachedNetworkImage` no acepta paths relativos
y los requests fallaban silenciosamente mostrando el ícono de imagen rota.

### Solución
**Flutter — `lib/services/api_service.dart`**
- `designImageUrl()` y `designImageBackUrl()` ahora usan `imageBaseUrl` (que ya
  existía en el servicio y devuelve `Uri.base.origin` en web, garantizando URLs
  absolutas para `CachedNetworkImage`).

---

## Fix C — Imágenes en directorio (FIX-IMGDIR)

### Problema
Todos los archivos generados (PNGs de flux, mockups frente/reverso, SVGs de paleta y
print) se guardaban planos en la raíz de `/app/outputs/`, mezclando todos los
artefactos sin organización.

### Solución
**Backend — `backend/infrastructure/comfyui/__init__.py`**
- `generate()`: guarda imágenes en `outputs/images/{uuid}.png`
- `_poll_and_save()`: guarda mockups en `outputs/images/{uuid}_mockup_{side}.png`
- Crea el subdirectorio `images/` automáticamente si no existe.

**Backend — `backend/worker/gpu_worker.py`**
- Mockups frente/reverso compuestos (MADWAYS): `outputs/images/{stem}_mockup_front.png`
- SVG de paleta de colores: `outputs/files/{stem}_palette.svg`
- SVG de print: `outputs/files/{stem}_print.svg`
- El endpoint `GET /api/designs/{id}/image` ya soporta paths relativos con
  subdirectorios (el path traversal check usa `startswith(outputs_resolved)`).

> **Nota de migración:** Diseños generados antes de este fix tienen `image_url`
> con paths planos (ej: `abc123.png`). Seguirán funcionando porque los archivos
> siguen en `outputs/`. Solo los nuevos van a `outputs/images/`.

---

## Crashfix previo integrado (v54-crashfix)

Ver `APPLY_PATCH.md` original — ya aplicado en este zip:
- `_wait_ready` extiende a 180s si ComfyUI crasheó hace menos de 5 min.
- Fallo anticipado si `_poll_queue()` devuelve estado `error`.
- `_last_crash_ts` actualizado en todos los puntos de detección de crash.
- `VRAM_WARNING_MB` unificado a 1200 MB en `.env`.

---

## Archivos modificados

```
backend/api/routers/designs.py               ← FIX-SESSION (lock Redis)
backend/worker/gpu_worker.py                 ← FIX-SESSION (clear on done/error) + FIX-IMGDIR
backend/infrastructure/comfyui/__init__.py   ← crashfix previo + FIX-IMGDIR
frontend_flutter/lib/services/api_service.dart  ← FIX-SESSION + FIX-GALLERY
frontend_flutter/lib/screens/generate_screen.dart ← FIX-SESSION (409 handler + timeout clear)
.env                                         ← crashfix previo (VRAM_WARNING_MB)
OPTIMIZACIONES_RTX4050.md                   ← crashfix previo (docs)
```
