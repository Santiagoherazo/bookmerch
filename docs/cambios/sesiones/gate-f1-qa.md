# gate-f1-qa.md — QA · FASE 1 ola 2 (V2: criterio + feedback en galería)

**Rol:** QA · **Fecha:** 2026-09-20 · **Estado:** v1 · **Sin commits.**
**Contra:** `http://localhost:3000` (gateway :9000 / backend) con `X-Api-Key` del `.env` (`GATEWAY_API_KEY`), `V2_IDEA_SCORE=on` verificado desplegado.
**Evidencia:** `/tmp/opencode/ej5qa/ui/f1_qa/` (screenshots `b1_galeria.png`, `b2_feedback.png`, `b3_movil.png`, `C1/C2/C3…`, `ui_run.log`, `f1qa_results.json`).
**Sin commits.**

---

## A) Contrato / API

| # | Test | HTTP | Resultado |
|---|---|---|---|
| A1 | `GET /api/v2/ideas/criterio?book_id=4f9a0969…` (con key) | **200** | **PASS** — shape completo: `book_id, genero:'novela', corpus_examples:5, total_ideas:4, ideas[]` con `idea_index, nombre, angulo, idea_score, creatividad, cumplimiento, reglas{1..8}, parroting, parroting_bloqueado`. **`Llave que Brota` (idx1): `parroting=0.9592, parroting_bloqueado=true`** ✔. Valores reales: scores 0.150–0.175 (rojo por techo de creatividad, ver O-F1-1) |
| A2 | `GET criterio?book_id=00000000-…` (inexistente) | **404** | **PASS** — español: `{"detail":"Libro no encontrado (00000000-…)"}` |
| A3a | `POST feedback {idx2, like}` | **201** | **PASS** — `counts:{"like":3,"dislike":0}` (agregado por libro; ver O-F1-4) |
| A3b | **REPETIR** `like` idx2 | **201** | **PASS** — idempotente: `counts:{"like":3,…}` (no suma doble; la última acción manda y queda `like`) |
| A3c | `dislike` idx3 luego `like` idx3 | **201 / 201** | **PASS** — actualiza la última acción: `{like:3,dislike:1}` → `{like:4,dislike:0}` |
| A3d | `action:"meh"` | **422** | **PASS** — `loc:["body","action"] msg:"Input should be 'like' or 'dislike'"` (ver D-F1-1, mensaje en inglés) |
| A3e | `idea_index:999` | **422** | **PASS** — español: `"idea_index 999 fuera de rango: el libro tiene 4 ideas."` |
| A3f | book inexistente | **404** | **PASS** — español |
| A4a | `POST feedback` **sin key** | **403** | **PASS** — `"No autorizado: se requiere header X-Api-Key válido para modificar recursos"` |
| A4b | `POST feedback` **key inválida** | **403** | **PASS** — mismo mensaje |
| A4c | `GET criterio` **sin key** (GET público por diseño) | **200** | **PASS** |
| A4d | `POST feedback` con key válida | **201** | **PASS** — sin 500 |
| A4e | 422/casos de validación con key | **422** | **PASS** — nunca 500 |

**A total: 13/13 PASS.**

---

## B) UI Chromium — `/gallery/4f9a0969…` (libro_prueba, 4 ideas)

| Check | Resultado | Evidencia |
|---|---|---|
| Stickers por tile (4/4 con score) | **PASS** | `b1_galeria.png` — cada tile muestra su score (15/18/15/15) |
| Color del sticker según valor (score<0.35 → **rojo** en los 4) | **PASS** | `scoreCls: bg-red-500/80` en 4/4 (coherente con A1) |
| Badge **"repetida"** en ideas `parroting_bloqueado=true` (Cámara del Fuego idx0, Llave que Brota idx1) | **PASS** | 2/4 con badge; las otras 2 (parroting 0.13–0.17 < 0.55) sin badge ✔ |
| 👍/👎 por tile | **PASS** | 3 botones/tile (👍·👎·Variaciones) |
| **👍 clic → POST /api/v2/ideas/feedback 201** | **PASS** | response escuchado → `status=201` |
| Contador del header cambia local | **PASS** | `(oculto al inicio) → "👍 1 · 👎 0"`; botón pasa a estado verde activo |
| Botón "Generar más ✦" intacto | **PASS** (ajustado) | es un `<a>` RouterLink visible (mi primer assert buscaba `<button>`); "Más ideas ✚" presente |
| 0 pageerrors | **PASS** | — |
| Móvil 390px sin overflow horizontal | **PASS** | `dx=0` y 4 tiles renderizan (`b3_movil.png`) — nota: contenido 102px por shell, ver O-F1-3 |

**B total: 10/10 PASS.**

---

## C) Regresión EJ-7

| Ruta | Carga | pageerror | 404 app / 4xx inesperados |
|---|---|---|---|
| `/` (biblioteca) | PASS (body 756 ch) | 0 | — |
| `/gallery/70ecf7e6…` (harrypotter) | PASS (1169 ch) | 0 | — |
| `/skills` | PASS (8303 ch) | 0 | — |
| **Network global** | — | — | **0×404 de la app, 0×4xx/5xx inesperados** (listener `response` en toda la sesión) |

**C total: 7/7 PASS.**

---

## Defectos nuevos / observaciones

### D-F1-1 — (menor, calidad de error) 422 inconsistente en idioma
- `POST feedback` con `action:"meh"` → `msg` **en inglés** (`"Input should be 'like' or 'dislike'"`), mientras `idea_index` fuera de rango y los errores de libro son **en español** (`"…no encontrado"`, `"…fuera de rango…"`). El mensaje es claro, pero el idioma varía según el validador (Pydantic `literal_error` vs custom). Recomendación: `field_validator` custom con msg en español para consistencia con el resto del producto.
- **RESUELTO (QA F0–F4 cierre, 2026-09-22):** `v2.py` → `IdeaFeedbackRequest._action_mensaje_espanol` (`field_validator mode="before"`). Verificado en vivo: `{"type":"value_error","loc":["body","action"],"msg":"Value error, action debe ser 'like' o 'dislike'",...}`.

### D-F1-2 — (lección UX ya auditada, confirmada en QA) techo estructural rojo del score
- Sin `angulo` (todas vacías hoy), `creatividad=0.2` → `score ≤ 0.2` → **ninguna idea alcanza ámbar/verde**. Confirmado por API (0.150–0.175) y en pantalla (4/4 rojos). No bloquea F1 (comportamiento esperado pre-F2), pero **el sticker no discrimina** entre ideas hoy. Referencia: `ux-audit-f1.md` §1, TOP-1.

### D-F1-3 — (info) móvil 390px sin overflow pero columna de 102px
- En la pasada QA el "sin overflow" es **verdadero pero engañoso**: el shell mantiene `aside` fija de 240px → grid de galería de 102px donde sticker+badges+💚/👎 se solapan (medido). Pre-existente, no F1; documentado en `ux-audit-f1.md` §5/TOP-3.

### D-F1-4 — (info) agregación de `counts` y contador local
- `counts` del feedback son **agregado por libro** (upsert por book+idea; suman 1 voto por idea), y **no existe endpoint GET de counts** → la UI no puede mostrar "verdad del servidor"; el contador del header es de sesión local (muere al recargar). Si el producto quiere contadores de todos los usuarios, falta un endpoint de lectura (o el payload `counts` de respuesta por-idea). Esperado según instrucción; validación de **consistencia** (no valores) hecha ✔.

### O-F1-5 — regresión EJ-7 limpia
- 0 404 de la app y 0 4xx/5xx en toda la pasada C (a diferencia de run1 de EJ-7 con el 404 del design borrado — acá no hay rutas muertas ni 429). Indica que el rate-limit no se disparó en la pasada de 5 páginas.

---

## Resumen
- **A (contrato): 13/13 PASS · B (UI): 10/10 PASS · C (regresión): 7/7 PASS — 30/30.**
- Sin 500s, sin pageerrors, sin 404 de app, gateways 403/422/404 correctos, idempotencia de feedback verificada.
- Defectos nuevos: **D-F1-1** (idioma de 422) y observaciones O-F1-2..4 (en su mayoría ya apuntaladas por la auditoría UX de la misma ola). Nada bloqueante para F1.