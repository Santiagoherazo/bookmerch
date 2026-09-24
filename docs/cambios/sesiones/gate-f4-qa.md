# gate-f4-qa.md — QA · FASE 4 (docencia angular + única-fuente del corpus)

**Rol:** QA · **Fecha:** 2026-09-22 · **Estado:** v1 · **Sin commits.**
**Fase 4 (brain/diseño):** E5 única-fuente de `gemini_examples.json` + E6 pedagogía
angular (winner/loser humano, ángulo canónico) + ruteo de fallo 429→self-teacher
local + **%fail-open silencioso = 0** (medible).
**Flags:** `V2_UNICA_FUENTE=on` (estructural) · `V2_TEACHER_ANGULAR=off`
(dormant — la pedagogía de F6 solo se activa con reporte A/B, igual que GEMINI_TEACHER).

---

## A) E5 — Única-fuente del corpus (orchestrator · backend · gpu-worker)

| Check | Resultado | Evidencia |
|---|---|---|
| Orchestrator comparte `/app/uploads` con backend/worker (mount `./uploads`) | **PASS** | docker-compose: `./uploads:/app/uploads # F4 E5` en servicio orchestrator; antes tenía copia propia (`./orchestrator:/app` duplicaba `uploads`) |
| Divergencia histórica resuelta con merge idempotente | **PASS** | `backend/scripts/merge_gemini_examples.py`: runtime (47) ⊇ orchestrator (30) → merge diverge +0, sin claves fantasma arrastradas |
| `gemini_examples.json` IDÉNTICO en los 3 contenedores | **PASS** | md5 `b30294f791143224fb037b439dd3cb21` en `bookmerch-backend`, `bookmerch-orchestrator` y `bookmerch-gpu-worker` |
| Recrear servicios no rompe el corpus | **PASS** | `docker compose up -d --no-deps backend gpu-worker orchestrator` → 3 contenedores healthy, md5 estable pre/post |
| Idempotencia | **PASS** | md5 estable antes/después de volver a correr el merge |

## B) E6 — Pedagogía angular (flag dormant) + trazabilidad de origen

| Check | Resultado | Evidencia |
|---|---|---|
| `GeminiExample` con `winner_angulo` / `loser_failure` / `origin` | **PASS** | campos nuevos con default — el contrato desplegado no cambia |
| Rúbrica ángulo en teacher (test SOLO-ESTE-LIBRO) | **PASS** | `_angulo_rubric` inyectada en `evaluate_and_teach_ideas` solo con flag ON; canonical via `ANGULOS_BRAIN_V2`/`canonical_angulo` |
| Winner humano (aprobación) → ejemplo `generate_ideas` con angulo canónico | **PASS** | hook en `designs.py::approve_design` → `commit_winner_example`; test: `origin=human_winner`, `winner_angulo=OBJETO_COTIDIANO→EMBLEMA` |
| Loser humano (descarte) → anti-ejemplo aislado | **PASS** | hook en `designs.py::delete_design` → `commit_loser_example`; categoría `generate_ideas_anti` aislada, `loser_failure` registrada |
| Flag OFF ⇒ no se toca el corpus (docencia inactiva por defecto) | **PASS** | tests: `commit_winner/loser` con flag OFF = no-op (count sin cambios); corpo md5 sin mutación (A) |

## C) Ruteo de fallo 429 / timeout → self-teacher local

| Check | Resultado | Evidencia |
|---|---|---|
| Fallback local si Gemini falla en ideas (`local_chat_fn` = `OllamaLlmAdapter._chat`) | **PASS** | `gpu_worker.py` pasa `c.llm._chat`; `asyncio.wait_for(150s)`, `max_tokens=2600, num_ctx=4096` |
| Origin del ejemplo marcado `self_teacher` (auditable) | **PASS** | test: ejemplo vía fallback → `origin=self_teacher` |
| Sin flag ⇒ el fallback local NO se invoca | **PASS** | test: local_chat_fn no llamado con V2_TEACHER_ANGULAR=off |
| Fallback devuelve basura ⇒ fail-open contado, ejemplo NO guardado | **PASS** | test: `ideas_local_fallback` en contadores |

## D) %fail-open silencioso = 0 (centralizado y medible)

| Check | Resultado | Evidencia |
|---|---|---|
| Todo fallo del teacher loguea ERROR + contador | **PASS** | `_fail_open(kind, detail)` en agote de `_gemini_teach_json`, timeout de presupuesto y fallback local |
| `GET /api/skills/gemini/teacher/stats → f4.teach_fail_open` | **PASS** | respuesta en vivo: `total:0` (sin fallos); `teacher_angular:false`, `unica_fuente:true`, `corpus_md5` coincide con (A) |
| Agote de intentos cuenta +1 y devuelve None (sin romper pipeline) | **PASS** | test: `counts.teach_json == 1` tras agotar; safety-block devuelve None |
| Bloqueo de safety NO es un fallo de alcance (None, no ruido) | **PASS** | test: return None, sin contador de timeout |

## E) Suite + estado

| Check | Resultado | Evidencia |
|---|---|---|
| Nuevos tests F4 | **PASS** | `backend/tests/test_f4_teacher_angular.py` — 10/10 |
| Suite completa | **PASS** | **182 passed** (172 anteriores + 10 F4) en `gpu-worker` (pytest reinstalado tras recreate) |
| Worker con código nuevo y pollando | **PASS** | `docker restart bookmerch-gpu-worker` (idle + cola vacía) → `BLPOP esperando job` |
| Sin commits | **PASS** | cambios sin commitear a disposición del lead |

---

## Pendientes / notas para F5+

- `V2_TEACHER_ANGULAR` queda en OFF hasta reporte A/B (la docencia angular de F6 no escribe al corpus).
- Persistencia en memoria: `_FAIL_OPEN_COUNTERS` se resetea al reiniciar backend — suficiente para diagnóstico; si F5 pide historial, migrar a redis.
- El endpoint de Gemini (llm.santiagoherazo.ddns.net caído) impide validar la rama angular en vivo; cubierta por tests con fakes. `GEMINI_TEACHER=off` sigue activo.
- Gate F3, B1/B2/C1/C2/D cerrado formalmente en `gate-f3-qa.md`.