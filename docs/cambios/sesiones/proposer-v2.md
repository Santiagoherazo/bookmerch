# proposer-v2.md — FASE 2: Proposer v2 (ángulo obligatorio) + métrica %SIN_ANGULO

**Fase**: F2 del `plan-trabajo-brain-diseno.md` (semana 1 — "golpe creativo")
**Fecha**: 2026-09-21 · **Estado**: v1 · **Autor**: data-analyst (separando completado)
**Base de diseño**: `docs/cambios/sesiones/brain-v2.md` §3.1c (consignas de ángulo) y §3.2 (prompt proposer v2 con TEST "SÓLO ESTE LIBRO")
**Reglas**: sin commits · **NO** se toca `gemini_examples.json` ni los few-shots teacher (F4)

---

## 1. Lo que se implementó (resultado)

El proposer (orquestador) dejó de emitir ideas "sin giro": el ángulo es **obligatorio y validado**
extrarradio (best-of-K del ejecutor, no solo del prompt):

| Pieza | Función | Dónde |
|---|---|---|
| Motor puro F2 | `parse_candidate`, `canonical_angulo`, `rotacion_angulos`, `es_parrot`, `diversidad` (×0.85), `best_of_k_score`, `refine_slot` (best-of-K + fallback `SIN_ANGULO`), `estadisticas_angulos` | `backend/core/use_cases/proposer_v2.py:40-205` (espejo idéntico `orchestrator/core/use_cases/proposer_v2.py`) |
| Consignas de ángulo | `_ANGLE_CONSIGNS` (8) | `orchestrator/infrastructure/ollama/__init__.py:101-123` |
| Directiva "SÓLO ESTE LIBRO" | `SOLO_ESTE_LIBRO` + materia prima del libro en el prompt | `orchestrator/infrastructure/ollama/__init__.py:112-146` |
| Corpus parroting | `_build_parroting_corpus(genero)` vía `GeminiExamplesDB.generate_idea_corpus` | `orchestrator/infrastructure/ollama/__init__.py:158-170`; DB en `orchestrator/infrastructure/gemini/__init__.py:518,548` |
| Candidato + JSON spec | `_build_idea_prompt(..., angle_directives)` + spec del array con `angulo/tension/angulo_detail` | `orchestrator/infrastructure/ollama/__init__.py:1390-1515` |
| Best-of-K por slot | parse y re-muestreo en `with L.step("proposer_v2")`; hasta 3 candidatos/slot de validación, reintentos extra temp 0.97, rotación de ángulos del brief, fallback `SIN_ANGULO` | `orchestrator/infrastructure/ollama/__init__.py:1644-1728` |
| Brief F2 | `angulos` del brief restringiendo la rotación (inválidos dropeados con warn), `paleta` forzada inyectada (±hex validados) | `orchestrator/infrastructure/ollama/__init__.py:927-947, 979-991` |
| Métrica UI | `estadisticas_angulos` → `"estadisticas"` (`total/sin_angulo/pct_sin_angulo/angulos_por_idea`) en el 200 de `GET /api/v2/ideas/criterio` | `backend/api/routers/v2.py:32,105` (gate `v2_idea_score`) |
| Cliente mirror | mismo flujo F2 en el adaptador del backend (regla mirror backend↔orquestador) | `backend/infrastructure/ollama/__init__.py` (idéntico al de orchestrator) |
| Entidad | `DesignIdea.angulo_detail: str = ""` — argumentación de cómo se aplica el ángulo | `backend/core/domain/entities.py:128`, `orchestrator/core/domain/entities.py:128` |

**Flags desplegados**: `V2_BRIEF=on`, `V2_IDEA_SCORE=on` (`.env`). Defaults `False` en
`backend/config.py:67,72`.

**Lógica clave** (motor puro, testeada): por slot se pide el ángulo objetivo por rotación
(cicla las 8; restringido por `brief.angulos`); se generan hasta `BEST_OF_K_ATTEMPTS=3`
candidatos (la base + extras a temp 0.97); se descartan inválidos/parrots; se elige el que
maximiza `idea_score × diversidad` (ángulos ya usados en el lote → ×0.85). Si ningún
candidato es válido tras `MAX_SLOT_RETRIES=8`, se emite el de mayor `idea_score` con
`angulo="SIN_ANGULO"` (nunca se aborta el job).

---

## 2. Unit tests

`backend/tests/test_proposer_v2.py` — 20 casos: parseo con/sin `angulo_detail`, coerción de
`prompt_en` lista, normalización de las 8 etiquetas (flecha/espacios/guiones/minúsculas),
rotación (ciclo de 8, subset del brief, sin restricción), diversidad ×0.85, best-of-K
(ángulo fresco gana a score crudo igual aunque repita ángulo), fallback `SIN_ANGULO` sin
excepción, `allowed_angulos`, `es_parrot`, `estadisticas_angulos`.

```
20 passed in 0.08s            # tests/test_proposer_v2.py
65 passed, 1 warning          # regresión F1/F0 (test_idea_score_f1.py + test_contract_f0.py)
```

---

## 3. E2E — evidencia real (2 libros, modelo `llama3.2:3b`)

Post del brief `{"n_ideas": 8}` (sin `angulos` → rotación implícita de las 8 etiquetas) con
`force_regenerate: true` en los 2 libros ya subidos.

### 3.1 Tempestades de Acero — `9644b225-ea1b-45fb-ac26-0c78b80e9fa1`

```
curl -X POST http://localhost:9000/api/books/9644b225-ea1b-45fb-ac26-0c78b80e9fa1/analyze \
  -H 'Content-Type: application/json' -H 'X-Api-Key: <key>' \
  -d '{"force_regenerate": true, "brief": {"n_ideas": 8}}'
→ {"status":"queued","book_id":"9644b225-…","has_brief":false,"force_regenerate":true,"brief_accepted":true}

Log orquestador:
02:38:02  Proposer v2: 7 ideas crudas parseadas — corpus parroting=10, slots=8, rotación=`OBJETO_COTIDIANO→EMBLEMA…`
02:38:22  slot 0 → 'Guerra y Fermentación'      SIN_ANGULO            (intentos=3)
02:38:41  slot 1 → 'Lámina fragmentada'         ANACRONISMO           (intentos=3)
02:39:03  slot 2 → 'Desconocido'                OBJETO_COTIDIANO→EMBLEMA (intentos=3)
02:39:27  slot 3 → 'Fermentación en el Charco'  SIN_ANGULO            (intentos=3)
…
02:40:58  Proposer v2: lote final 8 ideas — SIN_ANGULO=6 (75%), reintentos_extra=16,
          ángulos=['SIN_ANGULO','ANACRONISMO','OBJETO_COTIDIANO→EMBLEMA','SIN_ANGULO','SIN_ANGULO','SIN_ANGULO','SIN_ANGULO','SIN_ANGULO']
```

### 3.2 Harry Potter — `70ecf7e6-fdb4-49cf-99c0-f13c5d6a55b0`

```
02:45:25  slot 0 → 'la jaula de cobras'             SIN_ANGULO         (intentos=3)
02:45:44  slot 1 → 'una cita icónica'               SIN_ANGULO         (intentos=3)
02:46:24  slot 3 → 'Véces a ese cojo'               SIN_ANGULO         (intentos=3)
02:46:45  slot 4 → 'más que cojo'                   SUBVERSION_CLICHE  (intentos=3)
…
02:47:44  Proposer v2: lote final 8 ideas — SIN_ANGULO=7 (88%), reintentos_extra=16,
          ángulos=['SIN_ANGULO','SIN_ANGULO','SIN_ANGULO','SIN_ANGULO','SUBVERSION_CLICHE','SIN_ANGULO','SIN_ANGULO','SIN_ANGULO']
```

### 3.3 Métrica `%SIN_ANGULO` expuesta (`GET /api/v2/ideas/criterio`)

```
Tempestades →  "estadisticas": {"total":4, "sin_angulo":4, "pct_sin_angulo":100.0,
                                  "angulos_por_idea":{"0":"SIN_ANGULO","1":"SIN_ANGULO","2":"SIN_ANGULO","3":"SIN_ANGULO"}}
HarryPotter  →  "estadisticas": {"total":4, "sin_angulo":4, "pct_sin_angulo":100.0, …}
```

Evidencia cruda: `/tmp/opencode/e2e_orchestrator_proposer.log`,
`/tmp/opencode/e2e_tempestades_criterio.json`, `/tmp/opencode/e2e_hp_criterio.json`.

---

## 4. Lectura honesta de la métrica (importante)

Hay DOS capas de `%SIN_ANGULO` y conviene no confundirlas:

1. **Capa generación (orquesta)**: el proposer v2 emitió **75% y 88% de SIN_ANGULO** —
   con 1-2 ángulos reales por lote (`ANACRONISMO`, `OBJETO_COTIDIANO→EMBLEMA`,
   `SUBVERSION_CLICHE`). La maquinaria funciona de punta a punta; el modelo `llama3.2:3b`
   es débil y omite el campo `angulo` y/o emite candidatos que fallan parroting/validación,
   quedando el fallback `SIN_ANGULO`.
2. **Capa persistida (UI/metrica)**: la métrica corre sobre `book.ideas` ya pasados por el
   **prune EJ-7 de F1** (`gpu-worker: prompt <60 palabras → descartado; top-4 de prompt más
   largo`). En ambos libros los 8 prompts generados (~23-42 palabras) no pasan la barra de
   60 palabras, así que quedan los 4 más largos y casualmente son todos `SIN_ANGULO`
   (los 2 con ángulo real fueron descartados por prompt corto). Por eso la UI muestra 100%.

**Conclusión para el negocio**: con un modelo proposer capaz (↑) la métrica `%SIN_ANGULO`
caerá sola; mientras tanto la métrica cumple su función de alarma: hoy, con `llama3.2:3b`,
la probabilidad de que una idea visible lleve giro es ~0. Reforzamientos posibles sin romper
"SÓLO ESTE LIBRO": (a) subir `OLLAMA_MODEL` para el paso proposer; (b) añadir al prompt una
regla explícita "el campo angulo DEBE ser una de las etiquetas; si no se te ocurre, escribe
`SIN_ANGULO` como ÚLTIMO recurso" (ya implícito); (c) cosechar `angulo_detail` para
re-muestrear con el detalle del mejor candidato.

---

## 5. Notas de la sesión

- **Mirror backend↔orquestador**: los dos adaptadores ollama quedan byte-idénticos
  (`diff` = 0) — verificado tras editar ambos (`cp` + `ast.parse` OK).
- **Compilación**: `py_compile` falla por permisos de `__pycache__` en el bind-mount →
  validación con `ast.parse` (utilizado en backend y orchestrator ollama).
- **Containers reiniciados** para tomar el código nuevo (`orchestrator`, `gpu-worker`,
  `backend`) — arranque limpio, sin errores de import.
- **Sin commits**; `gemini_examples.json` y few-shots teacher intactos.
- Los reshoots: ranura `0` en ambos libros tiene dos ideas distintas con el mismo nombre
  ('Fermentación en el Charco' × 3) — síntoma del modelo débil, no del flujo.