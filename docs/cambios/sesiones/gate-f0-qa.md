# gate-f0-qa.md — QA Gate FASE 0 (V2_BRIEF / Brief estructurado) — Resultado

**Fecha:** 2026-09-20 · **Estado:** v1 · **Autor:** QA (continuación EJ-7, misma sesión)
**Contra:** `http://localhost:3000` (frontend nginx → gateway :9000) con `X-Api-Key` del `.env`.
**Matriz de referencia:** `docs/cambios/sesiones/gate-f0.md` (data-analyst).
**Reglas respetadas:** sin commits · no se tocó el flag de entorno · F0 no escribe `gemini_examples.json` por diseño (pero ver O-G0-4).

---

## 0. Precondiciones (verificadas)

| Check | Resultado |
|---|---|
| `docker compose ps` | **Todos healthy** (backend, gateway, frontend, orchestrator, gpu-worker, ollama, comfyui, postgres, redis, minio) |
| `.env` → `V2_BRIEF=on` | ✓ (línea 111) |
| `docker-compose.yml` → `V2_BRIEF: ${V2_BRIEF:-off}` | ✓ (línea 405, placeholder presente) |
| Container backend: `V2_BRIEF=on` → `settings.v2_brief=True` | ✓ |
| Gateway X-Api-Key | ✓ validada (POST /api/* requiere key; GET público). Mutantes aceptados con la key del `.env` |
| Estado previo del stack de libros | Los 3 libros del entorno con contenido ya analizado (re-analizados por dev en iteración F0; ver O-G0-3) |
| Libro usado | `libro_prueba` `4f9a0969-9e42-4bc8-ac30-a1944b3d9748` — **NOTA: venía en `status=error`** con `OrchestratorLlmAdapter.generate_ideas() got an unexpected keyword argument 'brief'` (crash de un job de la iteración F0 con imagen anterior; los containers actuales ya traen el param `brief` en etapa backend↔orquestador — verificado dentro de los containers). El análisis (a) lo re-encoló y pasó OK. |

---

## 1. Matriz (a)–(e)

### (a) REGRESIÓN sin brief — **PASS**
- `POST /api/books/4f9a0969…/analyze` `{}` → **HTTP 202**
  `{"status":"queued","book_id":"4f9a0969-9e42-4bc8-ac30-a1944b3d9748","has_brief":false,"force_regenerate":false,"brief_accepted":false}`
- Job corrió a `done` (progress 100), sin errores de runtime en el worker:
  `ANALYZE … Caché hit (análisis) → llm_generate_ideas "Generando 15 ideas…" → 11 ideas crudas → Prune-EJ7`.
- **Red de seguridad EJ-7 activada:** el modelo local (llama3.2:3b) devolvió 11 ideas con `prompt_en` 37–54 < 60 palabras → **todas descartadas → conservando 4 de prompt más largo** → `ideas=4`. Cumple el criterio de la matriz ("≥1 idea válida o red de seguridad top-4").
- Evidencia: `run_worker_log`: `Caché hit — hash=e8c20d07…`, `11 ideas generadas en 127.04s`, `[#022] save_analysis … ideas=4`.

### (b) BRIEF VÁLIDO → 202 + aceptado — **PASS** (contrato; el gate pide no esperar calidad)
- `POST …/analyze` con `{"brief":{"n_ideas":8,"mood":"luminoso y esperanzador","tecnicas":["linocut","crosshatch"],"angulos":["FIGURA_OCULTA"],"vetos":["sombrero","lluvia"],"positions":["full_back","left_chest"],"paleta":["#2F4F7F","#F7F3E8"]}}` → **HTTP 202**
  `{"status":"queued","book_id":"4f9a0969…","has_brief":false,"force_regenerate":false,"brief_accepted":true}`
- **El brief SÍ viajó al proposer** (evidencia en worker):
  `Brief estructurado (F0) detectado en job — aplicando: ['n_ideas','mood','tecnicas','vetos']; pendiente de Fase 2/3: ['angulos→F2','positions→F3','paleta→F2']`
- El job completó a `done` (`ideas=4` de nuevo por Prune-EJ7; n_ideas=8 queda enmascarado por el prune). Las ideas de (b) expusieron `angulo=''`/`tension=''` — el LLM local aún no las emite (la promesa de enriquecimiento es F2, no F0; coherencia con gate-f0 §0 "pueden venir '' hoy").

### (c) BRIEF INVÁLIDO → **PASS** (BriefSpec, mensajes en español y específicos) · **Parcial** (client_brief libre sin validar, ver D-G0-1)
Sub-casos (todos `HTTP 422` con `detail=[]` pydantic, con `loc` por campo y `msg` en español):

| Caso | Payload | HTTP | `msg` |
|---|---|---|---|
| c1 n_ideas fuera de rango | `{"brief":{"n_ideas":99}}` | **422** | `n_ideas debe estar entre 4 y 12 (recibido 99)` |
| c2 ángulo inventado | `{"brief":{"angulos":["INVENTADO"]}}` | **422** | `angulo 'INVENTADO' no es una de las 8 etiquetas de brain-v2` |
| c3 paleta 6 hex | `{"brief":{"paleta":["#111…","#666"]}}` (6) | **422** | `paleta admite máximo 4 colores (recibidos 6)` |
| c3b hex inválido | `{"brief":{"paleta":["#12345"]}}` | **422** | validación de formato hex |
| extra=forbid | `{"brief":{"n_ideas":5,"campo_extra":1}}` | **422** | extra forbidden |
| tecnicas >5 / vetos >12 / positions >7 | 3 sub-casos | **422** | mensajes de límite por campo |
| c-brief-inexistente | brief **válido** `{"n_ideas":5,"mood":"sereno"}` sobre book 0000… | **404** | `Libro no encontrado (…)` — no es 422 ✓ |

Borde del matrix que **NO** valida la implementación (comportamiento pre-cambio; gate-f0 §0 declara los límites pero NO están implementados aún):

| Caso | Payload | HTTP real | Contra el gate |
|---|---|---|---|
| client_brief `""` | `{"client_brief":""}` (book inexistente) | **404** (aceptado) | esperado 422 → **gap** |
| client_brief `"   "` | ídem | **404** (aceptado) | **gap** |
| client_brief 2001 chars | ídem | **404** (aceptado) | **gap** |
| client_brief `\u0000` | `{"client_brief":"bad\u0000char"}` (book real) | **202** (aceptado; enqueue) | **gap + encola job** → **D-G0-1** |

Ningún 422 dejó el libro encolado ni con `client_brief` guardado (verificado: book siguió el flujo del caso (a) sin alteraciones).

### (d) CONTRATO `angulo`/`tension` en `GET /api/books/{id}/status` — **PASS**
- Post-(a) (sin brief), libro `done` 4/4 ideas, **todas con las claves `angulo` y `tension` presentes** (valor `""`; el contrato de la matriz admite ausente/null, y la implementación emite `""` — compatible con frontend que usa `?? ""`; no hay undefined).
  `claves por idea: [nombre, tipo, descripcion, elemento_central, paleta, prompt_en, negative_prompt, fuente_narrativa, angulo, tension]`
- Post-(b) (con brief): las 4 ideas también con `angulo=''`/`tension=''` — presencia garantizada; contenido depende de F2.
- **No ejecutado:** herencia en `/ideas/0/variations` — el matrix la marca "(si aplica)" y el usuario recortó (d) a `status`; queda como recomendación (job VARIATIONS ~1.5 min, sin bloqueo).

### (e) FLAG OFF ≡ ON sin brief — **PASS (config). El pytest determinista es del backend (fuera de alcance QA).**
- `docker-compose.yml` línea 405: `V2_BRIEF: ${V2_BRIEF:-off}` ✓ (retrocompatible por default off).
- `.env`: `V2_BRIEF=on` → container `settings.v2_brief=True` ✓.
- **No se cambió el flag** (instrucción del gate). El smoke HTTP con `V2_BRIEF=off` requeriría restart backends con otro env → **diferido** para backend-dev (el determinismo de seeds ya lo cubre su pytest `diff=0`, que no puede ejecutarse desde QA acá).

---

## 2. Regresión UI (Chromium real) — efectivo **19/19 PASS**

Script: `/tmp/opencode/uicheck/gate_f0_ui.js` (playwright-core, `/usr/bin/chromium` `--no-sandbox`, viewport 1440×900 + prueba móvil 390×720). Rutas: `/` (Biblioteca), `/gallery/4f9a0969…` (18 tiles), `/skills`.

| Check | `/` | `/gallery/…` | `/skills` | móvil 390px |
|---|---|---|---|---|
| Renderiza (body no vacío) | PASS 788ch | PASS 6472ch | PASS 8289ch | — |
| 0 pageerror | PASS | PASS | PASS | — |
| 0 overflow horizontal | PASS | PASS | PASS | PASS dx=0 |
| Nav con enlaces | PASS 8 | PASS 8 | PASS 7 | PASS 8 |
| Tiles/ideas renderizan | — | PASS 18 tiles | — | — |
| Sin mensajes de error en pantalla | — | PASS | — | — |

- **Galería:** 18 tiles renderizados (texto; las tarjetas de idea son de texto, **0 `<img>` por diseño** — verify en `GalleryView.vue` marcado `design-tile` + dots de paleta). El check de `img>=3` se ajustó a informacional.
- **"Desconocido · novela"** en galería = campo `autor` del análisis (el PDF de prueba no tiene autor); el título deriva correcto ("El jardín secreto"). No es defecto del gate.
- Errores de red de la pasada: **0×404 / 0×429** (a diferencia de EJ-7), sin rate-limit durante la navegación.
- `ui_results.json` y screenshots en `/tmp/opencode/ej5qa/ui/gate_f0/` (`Biblioteca_.png`, `Galería_libro_prueba.png`, `Habilidades__skills.png`, `movil_home.png`, `gallery_tiles.png`).

---

## 3. Defectos y observaciones

### D-G0-1 — (BUG contract gap, matrix (c) parcial, menor) `client_brief` libre NO validado
- gate-f0 §0 declara `client_brief` válido solo si `1 ≤ len(strip) ≤ 2000` y sin caracteres de control; la implementación (`AnalyzeRequest`) no tiene validador → `""`, `"   "`, 2001 chars y `\u0000` son **aceptados** (422→404/202); el caso `\u0000` además encoló un job (acá sin efecto porque el libro estaba `in_progress`, pero en un libro idle sería un job real con brief sucio).
- Reproducción: los 4 curls de la tabla (c) (columna "gap").
- Recomendación: `field_validator` en `AnalyzeRequest.client_brief` (strip no vacío, ≤2000, sin `0x00–0x1F`) o documentar explícitamente que la validación libre queda para F2.

### D-G0-2 — (BUG menor UI-visible) `book.error` STALE nunca se limpia en re-análisis
- `GET …/status` de libro_prueba tras el análisis (a) **exitoso** (done, 4 ideas) seguía devolviendo el campo `error` con el `TypeError` del crash previo de la iteración F0.
- Reproducción: estado previo del libro era `error` (crash de un job antiguo con imagen sin `brief`); tras re-analizar con imagen nueva → `done` pero `error` persiste (no se resetea al encolar/trabajar).
- Recomendación: borrar/timestrear `book.error` al inicio de cada ANALYZE o al guardar éxito.

### O-G0-3 — (observación gate de calidad) Prune-EJ7 deja 4 ideas con el modelo local débil
- En (a) y (b) el modelo devolvió ideas con `prompt_en` < 60 palabras y la red de seguridad dejó 4. Los 3 libros del entorno quedaron en **4 ideas** (libro_prueba 18→4; harrypotter 29→4 y Tempestades 12→4 por re-análisis de dev previos a la sesión). No rompe contrato (matriz (a) "≥1 vía safety net") pero degrada la vitrina de variantes. Recomendación: revisar umbral/min_sentences para modelos pequeños o reintento de lote.

### O-G0-4 — ⚠️ **FLAG del gate "no-touch" golpeado (AVISAR a lead): teacher escribió `gemini_examples.json` durante F0**
- El fase de worker (a)/(b) lanzó la evaluación asíncrona del teacher (`GeminiTeacher/ evaluar…`), que escribió `uploads/gemini_examples.json` (mtime 2026-09-20 20:41:58 local, coincidiendo con el fin del job (b)). La escritura NO proviene del camino del brief (F0 no escribe en esa fuente): es el mecanismo de aprendizaje del propio pipeline (v58.x, `evaluate_and_teach_ideas`) que dispara cualquier ANALYZE.
- El archivo además cambió de esquema desde EJ-7: ahora es **objeto por categoría** (`generate_ideas:novela`:7, `composition:novela`:5, `research:visual_references:novela`:7, …) con **TOTAL 39** (antes flat-list de 28). Este cambio lo hizo dev en iteración F0 (no nuestra sesión).
- Acción: confirmar con backend-dev el dueño del archivo (F4) y si el flujo ANALYZE de producción debe seguir escribiendo en F0 (el matrix pedía parar para no ensuciar la fuente de F4).

### O-G0-5 — (informacional) Galería muestra `Desconocido · novela` = `autor` del análisis del fixture (sin autor en el PDF). Título correcto por filename. No defecto.

---

## 4. Resultado del gate

- **Matriz contract (a)(b)(d)(e) + BriefSpec de (c): PASS.** 
- **(c) parcial:** la validación de `BriefSpec` es completa y con mensajes en español; las restricciones de `client_brief` (free-text) del gate §0 aún no están implementadas → **D-G0-1** (no bloqueante, decisión de alcance F0/F2).
- **UI:** 19/19 con 0 blank, 0 pageerror, 0 overflow, galería 18 tiles.
- **Defectos nuevos:** D-G0-1 (gap validación client_brief), D-G0-2 (error stale), más observaciones O-G0-3..5. **Ninguno rompe el contrato V2_BRIEF desplegado.**

## 5. Evidencia / artefactos

- Respuestas crudas: `/tmp/opencode/ej5qa/ui/gate_f0/a_response.txt` (+ matrices en este doc).
- UI: `/tmp/opencode/ej5qa/ui/gate_f0/*.png` y `ui_results.json`; script `/tmp/opencode/uicheck/gate_f0_ui.js`.
- Worker logs citados (ANALYZE 01:39 / 01:43 UTC): `brief aplicando: […]; pendiente F2/F3: […]`, `Prune-EJ7 … conservando 4`, `save_analysis ideas=4`.
- Pre-condiciones: `docker compose ps` (todos healthy), `.env` (`V2_BRIEF=on`), `docker-compose.yml:405`, `settings.v2_brief=True` (container).