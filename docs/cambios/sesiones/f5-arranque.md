# f5-arranque.md — FASE 5 (fine-tune): recon + plan + eval offline

**Rol:** F5 · **Fecha:** 2026-09-22 · **Estado:** v1 · **Sin commits.**
**Fase 5 (brain/diseño):** convertir el corpus docente (F4) en un modelo
especializado y **medir** que mejora las ideas. Incluye el primer y único
hallazgo de alcance: el "fine-tuning" hoy es destilación prompt-layer (bake-in
Modelfile), no entrenamiento de pesos — y un bug en el `/activate` que lo hace
inefectivo para el paso proposer.

---

## A) Qué existe HOY (recon del pipeline, `infrastructure/gemini/__init__.py`)

| Pieza | Dónde | Qué hace |
|---|---|---|
| `check_finetune_ready` | L1840 | ¿≥ `GEMINI_MIN_FINETUNE_EXAMPLES` (default 20)? ¿existe `FINETUNE_MODEL_NAME` en Ollama? |
| `export_training_jsonl` | L1878 | Dataset JSONL (`{"messages":[system,user,assistant]}`) desde `gemini_examples.json`. SOLO categorías `generate_ideas` y `refine_prompt` |
| `generate_modelfile` | L1943 | `FROM base` + SYSTEM + mejores few-shots bake-in + `PARAMETER` (temp 0.85, num_ctx 8192) |
| `run_finetune` | L2030 | export → Modelfile → `POST /api/create` (Ollama) → modelo `madways-llama3` |
| `activate` | skills.py L797 | cambia `os.environ["OLLAMA_MODEL"]` en runtime |
| Endpoints | skills.py L688+ | status /export /modelfile /run /activate |
| Motor de scoring | `core/use_cases/idea_score.py` + `proposer_v2._angulo_rubric` | `idea_score`, `cumplimiento`, `creatividad`, `reglas`, `parroting_score`, `estadisticas_angulos` — el mismo de `/api/v2/ideas/criterio` (read-only, validado en QA F1) |

**Dataset real hoy:** 47 ejemplos / 19 keys (md5 `b30294f1…`). Los **winners**
humanos de F4 caen en `generate_ideas` con `origin="human_winner"` y
`winner_angulo` canónico → **se incluyen** en el export. Los **losers**
(categoría `generate_ideas_anti:*`) quedan **fuera** del training por diseño
(no contaminan el bake-in; sirven para trazabilidad A/B).

## B) Hallazgo 1 — no es fine-tuning real (matiz de alcance)

`run_finetune` NO entrena pesos: Ollama solo soporta `FROM base + SYSTEM +
MESSAGE few-shots` vía `/api/create` (el propio código lo comenta: *"si Ollama
soporta /api/train en el futuro"*). Es destilación a nivel de prompt. El valor
**real y esperable** es: sistema + patrones angulares baked-in, cero few-shot
en cada llamada, más magro y reproducible. Un fine-tuning de pesos (LoRA via
llama.cpp/MLX) es posible pero es Otra Fase — quedó descartado del alcance F5 a
petición, salvo que el A/B muestre que el bake-in no alcanza.

## C) Hallazgo 2 — BUG: `/activate` no redirige el paso proposer

`container.py::_make_llm_config` (L66-79) construye el `OllamaConfig` en
**startup** desde `settings` (pydantic, cacheado). `generate_ideas` resuelve el
modelo con `cfg.proposer_model or cfg.model` (ollama L578/L853/L1620). Por lo
tanto mutar `os.environ["OLLAMA_MODEL"]` en `/activate` **no cambia el modelo
que genera ideas** — solo afecta a quien lee `OLLAMA_MODEL` del env en vivo.

> Estado: **BUG CONFIRMADO Y CORREGIDO 2026-09-22**. `RedisLlmConfigPort`
> ahora persiste el modelo activo en Redis (`llm:model`, mismo patrón que
> `llm:mode`): `set_model()`/`clear_model()` + `get_config()` aplica el override
> a `model` y `proposer_model` cuando existe. `/activate` (ahora protegido con
> `admin_required`) usa `c.llm_config.set_model(...)` en vez de mutar
> `os.environ`; se añadió `/deactivate`. Verificado en vivo: default
> `llama3.2:3b`/`proposer qwen2.5:7b` → override `madways-llama3` (ambos) →
> clear revierte. Sobrevive reinicios (persistido en Redis).

## D) Eval offline (scaffold entregado: `backend/scripts/eval_finetune.py`)

Flujo: init Postgres → libros analizados → corpus por género
(`GeminiExamplesDB.generate_idea_corpus`) → por modelo **(base vs finetune)**:
`adapter.generate_ideas(analysis)` (sin persistir) → score con el motor F1 →
agregado por libro y global → JSON.

```
python -m scripts.eval_finetune --models base,finetune --max-ideas 3 --limit 5
python -m scripts.eval_finetune --models base --book-ids 9644b225 --max-ideas 4 --out uploads/f5_eval.json
```

Métricas agregadas: `avg_idea_score`, `avg_cumplimiento`, `%con_ángulo`,
`%SIN_ANGULO`, `parroting_bloqueado` (umbral F1) + Δ base→finetune al final.
Libros objetivo QA: `4f9a0969` (libro_prueba), `70ecf7e6` (harrypotter),
`9644b225` (Tempestades) + 2 más del uploads. **Validado end-to-end** con
`--models base --limit 1` (postgres, corpus, generación `qwen2.5:7b` con
ángulo canónico, scoring). Costo aprox: ~4 min/idea por modelo → una corrida
completa 2×5×3 ≈ 45-60 min; planificar como tarea a background, no blocking.

## E) Resultado A/B y veredicto (2026-09-22)

Corrida: 3 libros (Tempestades de Acero, El regreso de los Potter, El jardín
secreto) × 2 modelos × 3 ideas. Motor F1, misma semilla de libros y prompt.

| Libro | base `qwen2.5:7b` | finetune `madways-llama3` | Δ |
|---|---|---|---|
| Tempestades de Acero | 0.83 | 0.79 | −0.04 |
| El regreso de los Potter | 0.88 | 0.75 | −0.13 |
| El jardín secreto | 0.92 | 0.88 | −0.04 |
| **Global** | **0.875** | **0.806** | **−0.07** |

- 100% `con_ángulo` en ambos modelos; todo `parroting_bloqueado=false`.
- **Veredicto: NO activar** `madways-llama3`. La destilación bake-in (Modelfile
  con 17 ejemplos) **no supera** al few-shot completo del base frente al motor
  F1; Δ global −0.07 y negativo en los 3 libros — consistente, no ruido.
- Interpretación: el base inyecta los mejores few-shots en CADA llamada; la
  destilación actual es un subconjunto estático. Con un corpus pequeño la
  ganancia de magr/velocidad no compensa la pérdida de cumplimiento.
- Si se quiere re-evaluar: corpus ≥ 40 winners en `generate_ideas`, o training
  real (LoRA) — el bake-in actual queda **descartado como mejora para F5**.
- El default sigue con proposer `qwen2.5:7b`; `madways-llama3` queda disponible
  en Ollama para pruebas manuales. No se toca `llm:model` en Redis.

## F) Rutas faltantes (plan de la próxima iteración)

1. ~~Fix del /activate~~ **CORREGIDO** (Redis `llm:model`, admin_required,
   `/deactivate`) — decidir activación finetune **solo si** un A/B futuro con
   más corpus da Δ > 0 y `%con_angulo` ≥ base.
2. **Incluir losers en eval** como señal negativa (las ideas no deben imitar a
   los `generate_ideas_anti`), sin sumarlos al dataset de entrenamiento.
3. Decidir **flujo automatizado**: runner CI/nocturno que exporte, entrene y
   corra el eval tras N winners nuevos (hoy el corpus es estático, 47 ejemplos).
4. Actualizar `skills.py` (finetune endpoints) si se aprueba el training real.

## Referencias

- Recon del pipeline: `backend/infrastructure/gemini/__init__.py` L1822-2119
- Config del modelo: `backend/container.py` L66-79; `infrastructure/redis`
  `get_config` L800-811
- Motor de scoring: `core/use_cases/idea_score.py`; `/api/v2/ideas/criterio`
  (`api/routers/v2.py` L68-107) — validado y baremo calibrado en QA F1
- Tests del motor: `backend/tests/test_idea_score_f1.py`, `test_proposer_v2.py`