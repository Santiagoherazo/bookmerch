# Sesión data-analyst — 2026-09-19 (EJ-2: aprender de libros y de materiales de diseño de moda)

Rol: data-analyst / AI Engineer — BookMerch.
Principios aplicados: espejos (siempre juntos), evidencia antes/después ejecutada
(no "dado por bueno"), sin mejoras sin métrica.

---

## 1. Resumen ejecutivo

El motor **no estaba aprendiendo de nada**: 0 ejemplos few-shot de Gemini, 0 docs
técnicos, finetune en 0/20, y el teacher de Gemini deshabilitado. El caso fijo
(`libro_prueba` = El jardín secreto) mostraba fallas objetivas: **0%** de `prompt_en`
con las 70 palabras mínimas para Flux, **0%** de nombres de máx. 4 palabras (estilo
"drop de colección"), y 44% de ideas sin `negative_prompt`.

Se hizo **una intervención de bajo riesgo y reversible**: curaduría de **10 few-shot
examples** que muestran aprovechamiento literario con ejecución de moda (estampa
editorial, streetwear, botánica narrativa), escritos en el contrato JSON exacto que
el motor ya inyecta. No se tocó ninguna línea de código (.py), ni espejos, ni
docker-compose, ni frontend.

Resultado medida con el MISMO caso fijo (mismo libro, mismo `force_regenerate`):

| Métrica (promedio de los 2 runs CON few-shots) | Antes | Control sin FS (misma sesión) | Después |
|---|---|---|---|
| Nombres de máx. 4 palabras | 0% | 28,6% | **72,3%** |
| `negative_prompt` presente | 56,3% | 28,6% | **100%** |
| `prompt_en` con specs DTG (isolated/white/DTG) | 43,8% | 100% | **100%** |
| Ideas con score global ≥7/8 | 0 | 1 | **10** |
| Score compuesto objetivo (0–1) | 0,742 | 0,750 | **0,84** |

Pendiente honesto: el gap de `prompt_en` ≥70 palabras **sigue en 0–17%** (el modelo
`llama3.2:3b` no alcanza la longitud aunque lo pidan los ejemplos). Es el siguiente
knob a atacar.

---

## 2. Auditoría (fase "antes")

### 2.1 Estado del conocimiento del motor (vía API)
```
GET /api/skills/gemini/teacher/stats
→ {"gemini_enabled":false,"total_examples":0,"by_category":{},
   "source_breakdown":{"gemini_teacher_examples":0,"self_taught_examples":0,...},
   "finetune_ready":false,"finetune_message":"Faltan 20 ejemplos más (0/20)",...}
```
```
GET /api/skills/gemini/examples?limit=100        → {"total":0,"examples":[]}
GET /api/knowledge/status
→ {"learned_styles":22,"custom_trends":0,"gemini_teacher_examples":0,
   "technical_docs":0,"minio":{"available":true,"object_count":37}}
```
- **gemini_examples.json no existía** (`find / -name` en container = vacío; backend
  usa `DATA_DIR` default `/app/uploads` = repo `uploads/`). Ojo: el orquestador
  (quien realmente genera ideas por RPC) usa su propio `/app/uploads` = repo
  `orchestrator/uploads/`.
- **learned-styles**: 22, pero la mayoría son "Estilo de prueba …" con `prompt_modifier`
  vacío o `"custom style, reference-based design"` — señales débiles, poco accionables.
- **technical_docs: 0** (cerebro técnico vacío a pesar de estar documentado y con API).
- **NPS**: no existe como métrica en el código. La proxy sería el score del teacher
  (no computable: `gemini_enabled=false`, 0 evaluaciones). Se definió un **score
  compuesto objetivo** (0–1) sobre criterios del propio prompt del sistema.

### 2.2 Caso fijo — baseline capturado AHORA (antes de intervenir)

Caso fijo = re-analizar `libro_prueba` (4f9a0969…) con `force_regenerate=true`,
esperar `done`, medir ideas con el script `/tmp/opencode/metrics.py` (criterios
objetivos: longitud de nombre, tipo no bursátil, _composicion_ con %, paleta hex,
`prompt_en` ≥70 palabras + specs, `fuente_narrativa` presente, `negative_prompt`).

Baseline (`libro_prueba_ideas_before.json` — 16 ideas del run previo a la sesión):

```
n_ideas=16
nombre_max4palabras:            0/16  (0,0%)   ← nombres tipo "Botánica Narrativa: Raíz Viva en el Jardín"
prompt_en_70_words:             0/16  (0,0%)   ← spec de Flux ignorada por completo
prompt_en_specs_dtg:            7/16  (43,8%)
negative_prompt_presente:       9/16  (56,3%)
tipo_ok_no_generico:           15/16  (93,8%)
descripcion_larga:             16/16  (100%)
composicion_formula:           16/16  (100%)
paleta_ok_3hex:                16/16  (100%)
fuente_narrativa_presente:     16/16  (100%)
duplicados_nombre: 0 · score_compuesto=0,742 · score_medio/8=5,94 · ideas≥7=0
```

#### Hallazgos de la auditoría (los knobs reales)
1. Los few-shots se inyectan en `_seeds_block` de `generate_ideas` **por género exacto**
   (`GeminiExamplesDB.get_best`, `strict=True`/v58.4). Con 0 ejemplos → no hay
   aprendizaje, y ningún libro los usa nunca.
2. El género se normaliza (`_normalize_genero`): `novela` NO está en el macro-map
   →  clave `generate_ideas:novela`.
3. La generación real corre en el **orquestador** (`OrchestratorLlmAdapter` RPC) →
   los few-shots los lee `orchestrator/uploads/gemini_examples.json`, NO el de
   `uploads/`. Para que estadísticas y generación coincidan hay que mantener ambos.
4. Los 2 espejos de Ollama están **divergidos en el working tree** (pre-existente):
   `backend` usa `_dedupe_ideas` (nombres exactos), `orchestrator` usa `_dedup_ideas`
   (jaccard/overlap 0,58 + ratio 0,60). Riesgo de comportamiento distinto según proceso.
5. Las ideas del baseline violan reglas que el prompt ya exige (`nombre ≤4 palabras`,
   `prompt_en ≥70 palabras`) → el problema no es "falta de instrucción" sino de
   **ejemplos de nivel**: el modelo copia formas malas. Y no hay ningún few-shot
   que lo corrija.

---

## 3. Intervención (UN cambio, bajo riesgo, con métrica)

**Qué se cambió**: se escribió `gemini_examples.json` con **10 few-shot examples
curados** (aprovechamiento literario + ejecución de moda), schema exacto
`GeminiExample` (id, category, input_context, ollama_output, ideal_output,
score_before, score_after, genero, tipo, tags, created_at), con `score_after=9,5`
para que `get_best` los seleccione.

```
generate_ideas:novela      → 2 (Llave que Brota [botánica secreta] / Cámara del Fuego [estampa editorial])
generate_ideas:fantasia    → 2 · generate_ideas:romance → 1 · generate_ideas:oscuro → 1
generate_ideas:__no_genre__→ 1 (fallback sin género)
composition:novela         → 1 · combination:novela → 1 · refine_prompt:novela → 1
```

El contenido enseña: nombres drop (≤4 palabras), `composicion` con %/posición/jerarquía,
`prompt_en` ≥80 palabras con técnica concreta (botanical engraving, etching, screen
print, editorial still life) y material del libro citado en `fuente_narrativa`.

**Archivos tocados** (solo datos):
- `uploads/gemini_examples.json` — creado (canónico, dueño root por bind del container).
- `orchestrator/uploads/gemini_examples.json` — creado (lo lee el proceso de generación).

**Por qué esta opción** (vs las otras dos):
- Afinar bloques de prompt en los 2 espejos = más contexto en un modelo 3b que ya
  ignora specs → riesgo alto de no cambiar nada (como prueba el baseline 0%).
  Además toca código + obliga a replicar en 2 archivos.
- Ajustar umbrales por env: no agrega conocimiento de moda/libros, solo calibra.
- Curaduría de few-shots: ataca el hallazgo #5 (falta de ejemplos de nivel), es
  reversible (borrar el archivo), y NO toca código.

**Sin cambios de código**: `ast.parse` OK en ambos espejos (verificado, eran válidos
antes y no se modificaron). No se tocó docker-compose ni frontend.

---

## 4. Re-evaluación ("después") — mismo caso fijo con evidencia

Se ejecutaron 3 runs completos + verificación de inyección (cada uno ~3 min, polling
hasta `done`):

### 4.1 Inyección verificada (orquestador)
```
[2026-09-20 00:27:10] INFO → GeminiTeacher: 4597 chars de few-shots inyectados en generate_ideas
[2026-09-20 00:27:10] INFO → GeminiTeacher: 476 chars de few-shots de COMPOSICIÓN inyectados
[2026-09-20 00:27:10] INFO → GeminiTeacher: 496 chars de few-shots de COMBINACIÓN inyectados
```
Antes era imposible (0 ejemplos); ahora las 3 dimensiones se inyectan. Además los
`tipo` generados pasan a incluir **los tipos exactos de los ejemplos curados**
(`botánica secreta`, `estampa editorial`) — evidencia de imitación del nivel pedido.

### 4.2 Métricas (script idéntico, datos desde postgres `books.ideas`)

| Métrica | BEFORE | CONTROL (sin FS) | AFTER run 1 | AFTER run 2 (final persistido) |
|---|---|---|---|---|
| n_ideas | 16 | 14 | 12 | 14 |
| nombre ≤4 palabras | 0% | 28,6% | 66,7% | **78,6%** |
| tipo no genérico | 93,8% | 100% | 100% | 85,7% |
| descripcion ≥10 palabras | 100% | 100% | 100% | 100% |
| paleta 3 hex válidas | 100% | 71,4% | 100% | 100% |
| `prompt_en` ≥70 palabras | 0% | 0% | 16,7% | 0% |
| `prompt_en` con specs DTG | 43,8% | 100% | 100% | 100% |
| `negative_prompt` presente | 56,3% | 28,6% | 100% | 100% |
| `fuente_narrativa` presente | 100% | 100% | 100% | 100% |
| score compuesto (0–1) | 0,742 | 0,750 | 0,854 | 0,830 |
| score medio por idea (/8) | 5,94 | 6,00 | 6,83 | 6,64 |
| ideas con score ≥7 | 0 (0%) | 1 (7,1%) | 10 (83,3%) | 10 (71,4%) |
| clichés prohibidos (cristal/reflejo/espejo) | 0 | 2 | 0 | 0 |

**Lectura de la evidencia:**
- El control (misma sesión, sin few-shots) reproduce el baseline pobre (0,750 vs
  0,742 antes) → la mejora NO es ruido de temperatura/permutación; es atribuible a
  la curaduría. Run a run se mantiene el salto en nombre ≤4 palabras (66–79% vs
  0–29%), `negative_prompt` (100% vs 29–56%) y score (0,83–0,85 vs 0,74–0,75).
- **Gap no resuelto**: `prompt_en` ≥70 palabras sigue ~0-17%. Especulando con
  evidencia: los ejemplos SÍ muestran prompt_en largos, pero `llama3.2:3b` con
  `num_ctx=14336` y JSON de 15 ideas recorta porque se le acaba la ventana de
  generación (máx 3200 tokens/idea batch). Es el próximo knob (ver plan).
- **Trade-off medido**: con few-shots el prompt crece ~5,6 KB → el Lote 2 a veces
  entrega 4/7 en vez de 7/7 (run 1: 12 ideas). Seguimiento del diagnóstico #1 de
  `creatividad.md` (contexto compite).

### 4.3 Estado final verificado
- `GET /api/skills/gemini/teacher/stats` → `total_examples:10`, finetune **10/20**.
- `GET /api/skills/gemini/examples?limit=100` → 10 ejemplos listados (5 géneros).
- Libros: Tempestades done/11 · harrypotter done/29 · libro_prueba done/14 (persistido
  con few-shots activos).
- `ast.parse` OK en los 2 espejos + JSON válido en los 2 archivos.

### 4.4 Incidente y restauración (QA transparente)
Tras un restart del orquestador, un job atascado de Tempestades falló por DNS
transitorio (`[Errno -3] Temporary failure in name resolution` → `status=error 65`).
Restauración ejecutada: re-análisis `force_regenerate=true` → `done 100%` (11 ideas).
Nota QA: la API no limpia el campo `error` al re-analizar con éxito (cosmético,
pre-existente).

---

## 5. Plan de entrenamiento continuo (libros + moda)

### 5.1 Pipeline automático (el "self-teach" real)
1. **Habilitar `GEMINI_API_KEY`** en `.env` del backend. Con eso, tras cada cosecha,
   `evaluate_and_teach_ideas/composition/combinations` puntúan y generan few-shots
   automáticamente por género (umbral `GEMINI_SCORE_THRESHOLD=6.5`, cooldown 300 s).
   Hoy el teacher está en modo no-op y SOLO sirven los ejemplos curados.
2. **Mantener sincronizado** `uploads/gemini_examples.json` (canónico, API/backups) y
   `orchestrator/uploads/gemini_examples.json` (runtime). Opciones: montar `./uploads`
   en el orquestador (recomendado, un solo lugar) o un sync post-teach.

### 5.2 Qué subir y cómo
| Conocimiento | Vía | Cómo | Métrica de éxito |
|---|---|---|---|
| Estilos por imágenes de moda reales | `POST /api/skills/learn-style` | Purgar los ~10 placeholders de test con `prompt_modifier` vacío y subir imágenes reales: streetwear editorial, serigrafía 2–3 tintas, tipografía agresiva, minimal flat. Endpoint multipart (front + ref y opcional back). | % de reportes cuya `refine_prompt` usa `prompt_modifier`/`composition_layout` del estilo; N refs por prenda |
| Manuales técnicos de producción | `POST /api/technical-docs/upload` | Subir manuales DTG/DTF, serigrafía, Pantone, tipografía y construcción de prenda (PDF/TXT/MD ≤50 MB). Hoy hay 0 docs. | `_technical_guide` inyectado en `generate_ideas` + `technical_section_block` en `refine_prompt` (ver logs); ideas que se reformulan por viabilidad |
| Few-shot examples por género | `gemini_examples.json` (curar) + auto-teach | Completar los géneros del macro-map (terror, finanzas, ciencia ficción, historia, autoayuda…) con el formato de esta sesión; apuntar a ≥20 totales. | `GET /api/skills/gemini/examples` por categoría/género |
| Fine-tune real de Ollama | `GET /api/skills/gemini/finetune/export` + `POST /api/skills/gemini/finetune/run` | Cuando haya ≥20 ejemplos (hoy 10/20). Activar en runtime con `FINETUNE_MODEL_NAME` (worker + orquestador). | NPS/score de ideas pre- y post-finetune contra el mismo caso fijo |
| Libros como fuente de aprendizaje | `POST /api/books/upload` (ya) | Cada análisis ya alimenta `NarrativeMatrix`/`GenreRouter`. El paso siguiente es que cosechas de baja calidad (score bajo = `GEMINI_SCORE_THRESHOLD`) generen ejemplos automáticos con el teacher. | nº de ejemplos auto-generados por semana |

### 5.3 Cadencia sugerida
- Semana 1: habilitar `GEMINI_API_KEY`, purgar estilos de prueba, subir 5–8 estilos
  de moda reales + 3 docs técnicos (DTG + Pantone + tipografía). Re-medir caso fijo.
- Semana 2: completar ejemplos curados a los 10 géneros macro (≥20 totales) y
  disparar el primer finetune `madways-llama3`. Comparar few-shot vs finetune.
- Roadmap (pendientes de sesión): restaurar el panel de imágenes en la UI Vue
  (existía en Flutter) y permitir subir libros/videos para aprendizaje.

---

## 6. Riesgos y deuda técnica detectados

1. **Espejos divergidos (pre-existente)**: `backend` `_dedupe_ideas` vs `orchestrator`
   `_dedup_ideas` con jaccard. El comportamiento de dedup depende del proceso.
   Recomendación: unificar a la versión jaccard del orquestador (la que realmente corre).
2. **Doble archivo de ejemplos**: `uploads/` y `orchestrator/uploads/` deben mantenerse
   en sync (ver 5.1).
3. **Prompt largo vs modelo 3b**: few-shots suman ~5,6 KB; el Lote 2 puede entregar
   menos ideas. Evaluar `num_ctx` y/o recortar a 1 ejemplo de ideas por lote.
4. **`prompt_en` ≥70 palabras sin resolver**: el próximo experimento más prometedor es
   subir `GEMINI_MAX_EXAMPLES`/reforzar el filtro de validación post-parse, o comentar
   el techo de 70 palabras con el modelo en el `system`.

---

## 7. Archivos y verificaciones

**Cambio único (datos, reversible)**:
- `uploads/gemini_examples.json` (nuevo, 10 ejemplos)
- `orchestrator/uploads/gemini_examples.json` (nuevo, mismo contenido)

No hubo cambios en código. No se tocó frontend, docker-compose ni `gpu_worker.py`.

**Verificaciones ejecutadas (con salida)**:
- `python3 -c "import ast; ast.parse(...)"` → OK en `backend` y `orchestrator` ollama mirrors.
- `json.load` → OK en ambos `gemini_examples.json` (10 ejemplos, 19.840 bytes).
- `GET /api/skills/gemini/teacher/stats` → 0 → **10** ejemplos; finetune 0/20 → **10/20**.
- Orquestador log: `GeminiTeacher: 4597/476/496 chars de few-shots inyectados`.
- Control (sin few-shots): 0,750 score → sin mejora; con few-shots: 0,83–0,85.

Métricas crudas de los 3 runs: `/tmp/opencode/libro_prueba_ideas_{before,control,after,after2}.json`