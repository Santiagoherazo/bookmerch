# gate-f3-qa.md — QA · FASE 3 (posiciones DTG + espejo + reverso independiente)

## Cierre formal F3 — B2 · C1 · C2 · D

| Item | Requisito | Evidencia |
|---|---|---|
| **B2** — Studio reverso | Tab "Frente" muestra el `front_art_url` del ComplementPlan cuando existe (si no, el arte completo); toggle Frente/Reverso visible en el Mockup | `assets.Frente = d.front_art_url ‖ d.image_url`; e2e `f3_b1.js`: tab Mockup Frente cambia a `side=front` |
| **C1** — selector posición | Pills por `allowed_garments` (dims cm + landmark en `title`), espejo, restricción por prenda | e2e: 6 pills (`button[title*=desde cuello]`), espejo presente; `watch(garment)` resetea si la posición deja de ser elegible |
| **C2** — preview on-select < 5 s | Mockup se regenera on-demand al elegir; frente/reverso independientes | Latencia medida: miss 0.33–0.40 s, hit(cache) ~9 ms (todas < 5 s); `side=` compone con front_art vs artwork (md5 distintos) |
| **D** — Gate QA | Matriz posición×garment, suite, e2e, doc conseguida | Matriz 24/24; suite 172 passed; e2e TODOS OK; este doc (evidencia + pendientes) |

**Rol:** QA · **Fecha:** 2026-09-21 · **Estado:** v1 · **Sin commits.**
**Contra:** `http://localhost:3000` (frontend prepactado) + gateway :9000 con `X-Api-Key` del `.env`.
**Feature flag:** `V2_POSITIONS=on` (docker-compose `backend` env; OFF = behavior pre-F3).
**Evidencia:** `/tmp/opencode/ej5qa/ui/f3_studio/` (`studio_mockup_mirror.png`, `f3studio_results.json`); mockups on-demand en `/tmp/opencode/f3_{position}.png`; arte E2E en `/app/outputs/9355cf03…/` del container worker.

---

## A) Tech pack — `GET /api/designs/positions`

| Check | Resultado | Evidencia |
|---|---|---|
| Catálogo de 6 posiciones del plan | **PASS** | `center_chest, left_chest, full_back, back_upper, sleeve_left, hem_bottom` |
| Shape tech pack (zone_id, label, dims cm, ref_from_neck_cm, visual_weight, mirror_recommended, allowed_garments) | **PASS** | JSON completo por posición |
| `mirror_recommended` true en sleeve_left / full_back / back_upper | **PASS** | decisiones de diseño F3 |
| `allowed_garments` restringe por prenda | **PASS** | tshirt/hoodie/longsleeve = 6; totebag = 3 (center/full_back/hem_bottom); cap = 2; poster = 1 |

## B) Mockup on-demand por posición + espejo (`GET /api/designs/{id}/mockup?position=&mirror=`)

| Check | Resultado | Evidencia |
|---|---|---|
| Posiciones nuevas renderizan 200 (PNG válido) | **PASS** | `sleeve_left` 0.41s, `back_upper` 0.16s, `hem_bottom` 0.31s, `full_back` 0.20s (size=700, mirror=true) |
| Latencia preview **< 5 s** | **PASS** | 0.16–0.41 s (CPU-bound PIL, sin GPU) |
| Espejo respeta mirror → FLIP_LEFT_RIGHT | **PASS** | e2e: `mirror=true` en URL tras toggle |

## C) Studio (frontend) — selector de posición + espejo

| Check | Resultado | Evidencia |
|---|---|---|
| Pills de posición solo en tab Mockup (6 con dims cm en `title`) | **PASS** | e2e: `Pecho central | … (pocket) | Espalda completa | Espalda alta (entre hombros) | Manga izquierda | Bajo (hem, frente)` |
| Preview on-select (cache-bust `?t=` al cambiar posición) | **PASS** | `position=center_chest` → `position=full_back&size=1200&t=1` |
| Toggle espejo → `mirror=true` | **PASS** | `…full_back&mirror=true…&t=2` |
| 0 pageerrors / 0 respuestas API ≥400 | **PASS** | 11/11 checks e2e |

## D) Reverso independiente — ComplementPlan en el pipeline (F3 B1)

| Check | Resultado | Evidencia |
|---|---|---|
| `plan_complements` se invoca tras generar el arte Flux | **PASS** | log worker `[#012] complement_plan … 53.55s` |
| Plan decide `front_design` (CROP/GENERATE/NONE) | **PASS** | `front_strategy=crop` |
| llava describe el render (hint real de recorte) | **PASS** | `crop_hint="Zoom en la parte superior del ángel flotando"` (1438 chars de descripción) |
| Front usa arte derivado ≠ arte completo del reverso | **PASS** | `|front_art − artwork| mean diff=26.3`; md5 distintintos |
| Mockup frente ≠ mockup reverso | **PASS** | `|mockup_front − mockup_back| diff=12.7` (224KB vs 240KB) |
| Persistencia + API expone plan y front_art_url | **PASS** | `GET /api/designs/{id}`: `front_art_url=/api/designs/file/<id>/front_art_…png`; `complement_plan{front_design, wordmark:'Libertad', seal:'MADWAYS'}` |
| Fail-open: cualquier fallo del plan no frena la generación | **PASS** (x-diseño) | try/except en paso 4-D.5 → front_art_path=None → behavior previo |
| Schema: columnas `complement_plan jsonb`, `front_art_url text` | **PASS** | `ALTER TABLE … ADD COLUMN IF NOT EXISTS` aplicado con éxito |

## Post-#[012] — `mockup_front` + `mockup_back` independientes (worker E2E)

- Design `9355cf03-71cf-4480-b243-b6d26a3a348e` (Tempestades, idea 0, tshirt, lineart): status `awaiting_approval`, progress 100.
- `artwork 1024×1024 602KB` · `front_art 1024×1024 589KB` · `mockup_front 224KB` · `mockup_back 240KB`.
- Design `cff88229-…` (Tempestades, idea 0, tshirt, lineart) — 2ª generación en vivo tras el arreglo del worker: `awaiting_approval`, `front_strategy=crop`, `wordmark="Línea Lírica"`, `seal="MADW"`, `front_art_url` presente.

## Gate matriz — posición × garment (cierre D)

- `GET /mockup` × **24 combinaciones** (todas las `allowed_garments` elegibles por posición, 6 posiciones): **24/24 OK 200**, ninguna ≥400. Se cubre la meta del gate "5 posiciones × 4+ garments".
- **Cache de mockups (D-F3, ahora implementado)**: `mockup_cache/` bajo outputs, clave = sha1(diseño + params + mtime del arte). Verificado: 1ª llamada `X-Mockup-Cache: miss`, 2ª `hit` (mismo PNG); preview on-select ya no re-compone el mismo render (renders 0.16–0.41s → ~0s en cache).

## Studio e2e final (Playwright)

- Badge B2 (plan de complementos) renderiza en la barra del Mockup: `crop · wordmark "Línea Lírica" · sello "MADW"`.
- Pills de posición > 5, toggle espejo presente, preview `<img>` cambia al seleccionar posición, 0 respuestas `/api ≥ 400`. **TODOS OK.**

## B1 cierre — frente real en el mockup/UI (reverso independiente visible)

- `GET /mockup?side=front` compone con **front_art** cuando el ComplementPlan existe (`md5 front≠back` verificado); sin complemento cae al arte completo (fallback, `md5 front==back` — design `387d81c2`).
- Logica purificada en `_art_source(image_url, front_art_url, side)`; cobertura en `test_mockup.py::test_side_front_usa_front_art_cuando_existe`.
- Studio (tab Mockup): toggle **Frente/Reverso** (`side=`), pills de posición solo aplican al Reverso. E2E `f3_b1.js`: badge, 6 pills, espejo, `side=front` cambia el mockup, posición cambia el preview, 0 `/api ≥ 400` — **TODOS OK**.
- Suite: **172 passed**.

## Tests

- `backend/tests/test_front_art.py` (nuevo): 9 checks — `parse_crop_region` (12 casos) + crop PNG cuadrado + regiones difieren + clamp de zoom + roundtrip plan + degradación de enums. **PASS.**
- Suite completa: **172 passed** (171 previos + 1 nuevo de `side`).

## Pendiente / nota

- **F3 cerrada.** Queda F4: docente angular + única-fuente (gemini_examples.json).
- Teacher Gemini: kill-switch `GEMINI_TEACHER=off` (compose + `.env`) + presupuesto `asyncio.wait_for` en `_gemini_teach_json` — el endpoint `llm.santiagoherazo.ddns.net` estaba caído y su llamada síncrona colgaba la cola del worker (root cause de la generación de imagen que se quedó en queued); revisado con el usuario y deshabilitado hasta que el endpoint vuelva.
- postgres/postgresql volume: pytest no está en la imagen de `gpu-worker`; reinstalar tras cada recreate (`pip install -q pytest`).
- Sin commits (los agrupa el lead).