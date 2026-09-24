# gate-f0.md — QA Gate FASE 0: Brief estructurado (V2_BRIEF) e I/O contract

**Fase**: F0 del `plan-trabajo-brain-diseno.md` (semana 1 — gate del plan)
**Fecha**: 2026-09-20 · **Estado**: v1 · **Autor**: data-analyst (IA), checklist para el agente QA
**Base de diseño**: `docs/arquitectura/io-sistema.md` + `brain-v2.md` (ángulos §2.1, proposer v2 §4)
**Reglas de la fase**: SOLO comportamiento/contrato (backend-dev implementa; esta matriz es la prueba). **NO** se escribe en `gemini_examples.json` ni se edita código de datos. Sin commits.

---

## 0. Contrato que el gate fija (nuevo en F0)

| Tema | Definición |
|---|---|
| Flag | `V2_BRIEF` (env, bool, default `true`). Con `false` → comportamiento legacy idéntico al actual. |
| `AnalyzeRequest.client_brief` | opcional; válido si `1 ≤ len(strip) ≤ 2000` y sin caracteres de control (`0x00–0x1F`). |
| Campos nuevos por idea | `angulo` ∈ una de las 8 etiquetas canónicas ∪ `"SIN_ANGULO"`; `tension` = string (1 frase, el giro). |
| Serialización | `GET /api/books/{id}/status` → `ideas[]` con `{"angulo", "tension"}` presentes **cuando existan** (ausentes/null si no hay brief y el modelo no los produce). |
| Promesa | `client_brief` DEBE entrar al proposer (seeds + prompt de ideas) y verse reflejado en `angulo`/`tension`. Sin brief → salida idéntica a hoy. |

**8 etiquetas canónicas** (`brain-v2.md §2.1`): `OBJETO_COTIDIANO→EMBLEMA` · `ANACRONISMO` · `METAFORA_MATERIAL` · `CONTRASTE_ESCALA` · `SUBVERSION_CLICHE` · `FIGURA_OCULTA` · `BIFURCACION_TEMPORAL` · `MICRO_EXTRAÑO`.

---

## 1. Precondiciones

- Entorno levantado (`docker compose up`), `OLLAMA_MODEL=llama3.2:3b` (modelo local débil — el gate DEBE pasar igual con él).
- Un libro de prueba subido y analizado sin brief (baseline): `book_id_A`.
- Un libro de prueba con el mismo contenido (o `force_regenerate=true` sobre A) para controles: `book_id_B`.
- Gateway: requests mutantes requieren `X-Api-Key` (inyectada por el frontend; en curl usar la misma).

---

## 2. Matriz de casos

### (a) REGRESIÓN — análisis sin brief (baseline)
- **Objetivo**: probar que el flujo heredado no se rompe con `V2_BRIEF=true` y sin brief.
- **Pasos**:
  1. `curl -X POST http://localhost:8000/api/books/{book_id_A}/analyze -H 'Content-Type: application/json' -H 'X-Api-Key: <key>' -d '{}'`
  2. Poll de `GET /api/books/{book_id_A}/status` hasta `status=done`.
- **Criterio PASS**:
  - Respuesta 202: `{"status":"queued","book_id":"…","has_brief":false,"force_regenerate":false}`.
  - `analysis` completo (personajes, simbolos, tono_dominante, cobertura_pct…).
  - ≥1 idea con `prompt_en ≥ 60 palabras` (o red de seguridad top-4 del prune EJ-7).
  - **Ausencia**: `ideas[].angulo`/`ideas[].tension` **ausentes o null** si el modelo no los produce.
- **Criterio FAIL**: 4xx/5xx != 202; status atascado (timeout > deadline); `has_brief:true` sin brief; ideas vacías sin red de seguridad.

### (b) BRIEF VÁLIDO → 202 y efecto en ideas
- **Objetivo**: un brief bien formado se acepta, viaja al proposer y produce `angulo`/`tension`.
- **Pasos**:
  1. Brief de prueba: `{"client_brief":"Prenda oscura, enfoque en la llave de hierro como símbolo de la memoria; evitar clichés de aventura; público adulto joven.","force_regenerate":false}`
  2. `curl -X POST http://localhost:8000/api/books/{book_id_B}/analyze -H 'Content-Type: application/json' -H 'X-Api-Key: <key>' -d '{"client_brief":"…","force_regenerate":true}'`
  3. Poll status hasta `done`.
- **Criterio PASS**:
  - 202 con `has_brief:true`.
  - En `status`: ≥5 ideas con **`angulo` ∈ 8 canónicos** (o `SIN_ANGULO` documentado) y `tension` string no vacío en **todas** las ideas que traen `angulo`.
  - Al menos 2 ángulos distintos por lote.
  - El `elemento_central` refleja el brief (ej.: si pidió "llave como memoria", la llave lidera el centro).
- **Criterio FAIL**: 202 pero ideas sin campos nuevos; `angulo` fuera de las 8 etiquetas; `tension` vacío; brief ignorado (output idéntico al libro sin brief pese a otro enfoque pedido).

### (c) BRIEF INVÁLIDO → 422 con mensajes
- **Objetivo**: validación Pydantic estricta y mensajes claros.
- **Pasos** (cada uno es un caso de 422):
  1. `client_brief: ""` (vacío)
  2. `client_brief: "   "` (solo espacios)
  3. `client_brief: "<u 20 000 caracteres>"`
  4. `client_brief` con `\x00` / `\n` / tab dentro del string
  5. `book_id` inexistente con brief válido (debe seguir siendo 404, no 422)
- **Criterio PASS**: HTTP **422** con `detail` = array `[{loc, msg, type}]` donde `msg` explica el motivo (min_length/max_length/whitespace/control-char). El libro NO queda encolado ni con `client_brief` guardado.
- **Criterio FAIL**: 200/202/500; 422 sin mensaje de campo; brief parcialmente guardado; se encola job aun rechazado.

### (d) CONTRATO — `angulo`/`tension` en `GET /api/books/{id}/status`
- **Objetivo**: verificar el contrato de serialización de ideas (punto de pérdida #4 del io-sistema).
- **Pasos**:
  1. Tras `(b)`, `GET /api/books/{book_id_B}/status`
  2. Tras `(a)`, `GET /api/books/{book_id_A}/status`
  3. (si aplica) `POST /api/books/{book_id_B}/ideas/0/variations` → verificar que las variaciones heredan `angulo`/`tension`.
- **Criterio PASS**:
  - En `(b)`: cada item de `ideas[]` tiene claves `angulo` (string ∈ canónicos ∪ `SIN_ANGULO`) y `tension` (string).
  - En `(a)`: las claves **no aparecen** (o `null`) — contractos compatibles (el frontend no pisa con undefined).
  - Variaciones: las ideas nuevas del job `VARIATIONS` también traen `angulo`/`tension` si la sesión las produjo (no se pierde en el enqueue/worker).
- **Criterio FAIL**: `KeyError` en frontend, claves ausentes en `(b)`, o `angulo:"sin_angulo"` en minúsculas (debe ser `SIN_ANGULO` canónico).

### (e) FLAG `V2_BRIEF` OFF ≡ ON **sin brief** (invariancia)
- **Objetivo**: garantizar que activar el flag nunca cambia la salida de sesiones sin brief.
- **Nivel macro (pytest, determinista — la salida de Ollama a temp 0.97 NO es reproducible)**:
  - Unit test sobre la construcción del prompt de ideas: con `V2_BRIEF=off` vs `V2_BRIEF=on` y `client_brief=None|""`, el `narrative_seeds_section`/bloque de contexto generado por el build del proposer debe ser **idéntico** (dif de strings = 0); con brief → bloque extra presente. (Esto aísla la regresión de prompt del ruido de muestreo.)
- **Nivel HTTP (smoke)**:
  1. `V2_BRIEF=false` → analizar sin brief → capturar `status` JSON.
  2. `V2_BRIEF=true` → analizar sin brief → capturar `status` JSON.
  3. Comparar **shape** (set de claves recursivo de `analysis` + `ideas[]`) idéntico; valores no comparables (nondeterminismo).
- **Criterio PASS**: pytest diff=0 en el bloque de seeds sin brief (con y sin flag); HTTP: misma shape, `has_brief:false` en ambos, y sin `angulo`/`tension` en ambos.
- **Criterio FAIL**: el flag inyecta secciones de brief fantasma; shape distinta; `has_brief` incoherente; el flag-off produce campos que el flag-on no (o viceversa).

---

## 3. Tabla resumen

| # | Caso | Entrada clave | Salida esperada | PASS si | FAIL si |
|---|---|---|---|---|---|
| a | Regresión sin brief | `POST analyze {}` → `status done` | 202 `has_brief:false`, ideas con prune EJ-7, sin `angulo` | 202 + status completo + ≥1 idea válida | ≠202, atascado, brief fantasma |
| b | Brief válido | `{"client_brief":"…","force_regenerate":true}` | 202 `has_brief:true`; `ideas[].angulo` ∈ 8 canónicos, `tension` no vacío, ≥2 ángulos/lote | campos nuevos presentes y en vocabulario | campos ausentes o fuera de vocabulario |
| c | Brief inválido | `""`·`"   "`·>2000ch·`\x00`  | 422 con `detail[].{loc,msg,type}` | 422 + mensaje por campo, sin job | 200/202/500, sin msg, job encolado |
| d | Contract status | `GET /books/{id}/status` post-b/post-a | idea con `angulo`/`tension` (b), sin claves (a); variaciones heredan | claves presentes en (b), ausentes en (a) | KeyError/sin claves en (b) |
| e | Flag off≡on sin brief | pytest diff prompt + 2 GETs | diff=0 (pytest) y shape idéntica | diff=0 y mismas claves | seeds fantasma, shape distinta |

---

## 4. Notas para QA / seguimiento

- **Orden de ejecución**: (a) primero siempre (baseline), luego (c) (no muta estado), luego (b)/(d), luego (e).
- **Determinismo**: nunca comparar valores de ideas entre runs (temperature 0.97). Solo shape, presencia/ausencia de campos, vocabulario y reglas de negocio.
- **No-touch**: si algún paso falla porque el teacher escribió `gemini_examples.json`, parar y avisar — F0 no escribe en esa fuente (F4).
- **Regresión visible hoy (pre-cambio)**: el caso (b) fallará en `angulo`/`tension` (campos inexistentes) y (c) permitirá `""` — eso es lo que esta espiga implementa. El gate se da por verde solo cuando backend-dev aterriza `V2_BRIEF`.
- **Artefactos**: adjuntar a este doc los diffs de shape de (a)/(e) y el resultado del pytest de (e) como evidencia del gate.

*Anexo: ejemplos de curl ya listos con payload mínimo para correr contra entorno local (puerto 8000, reemplazar `{book_id}` y `{key}`).*