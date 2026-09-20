---
title: Sistema de creatividad
description: Cómo el sistema va de un PDF de libro a ideas de merch con identidad real, y dónde ajustarlo
---

# Sistema de Creatividad — BookMerch

> Cómo el sistema va de un PDF de libro a ideas de merch con identidad real.
> Este documento describe **qué** genera cada componente, **cómo** se deciden
> sus argumentos y **dónde** vive cada knob para poder ajustarlo.

## Flujo general (libro → idea → diseño)

```
PDF ──► extracción (analyze_book) ──► BookAnalysis
                                        │
          ┌─────────────────────────────┤
          ▼                             ▼
   GenreRouter ──► DesignBlueprint   NarrativeMatrix ──► semillas (6 ejes)
          │                             │
          ▼                             ▼
   (contexto de tono/bloque)     PermutationSelector ──► top-15 semillas
          │                             │
          └──────────────┬──────────────┘
                         ▼
              generate_ideas (Ollama llama3.2:3b)
                         │
    GeminiTeacher / SelfTeacher (evalúa en background, inyecta few-shots la próxima vez)
                         ▼
              15 DesignIdea → DB → galería
                         │
              refine_prompt (idea→prompt Flux)
                         ▼
              generate_image_flux → mockup/print (fuera de este doc)
```

Puntos de entrada: `backend/worker/gpu_worker.py`.

---

## 1. Extracción — `analyze_book`

**Archivos:** `backend/infrastructure/ollama/__init__.py` (línea 490)
**Umbrales/argumentos:**
- `chunk_chars=12000`, `max_chunks=8` — `_split_into_reading_chunks` (línea 303):
  reparte ventanas de lectura a lo largo de **todo** el libro (no solo el inicio).
  Si el solapamiento entre ventanas supera 25% (`step < chunk_chars * 0.25`),
  devuelve un único fragmento (evita leerse casi lo mismo dos veces).
- Temperatura `0.35` (línea 614) — baja, porque aquí solo se **extrae**, no se crea.
- `_JSON_SCHEMA` (línea 562): qué campos extrae cada fragmento (personajes,
  escenarios, situaciones, acciones, frases_iconicas, simbolos, imagenes_iconicas,
  citas, paleta_sugerida, `tono_fragmento` de `TONE_BUCKETS`).

**Agregación (`_aggregate_chunks`, línea 618):**
- Título/autor: primer no-vacío. Género/época: **voto mayoritario** entre fragmentos.
- Temas ordenados por **frecuencia de menciones**.
- Mood: se combinan los moods de los fragmentos (pierde menos matices).
- Personajes/escenarios: merge por nombre, se queda el más descriptivo y rankea por `_menciones`.
- `tono_dominante` = el tone más votado entre fragmentos (`_compute_tone`, línea 389),
  con distribución adjunta (`tono_distribucion`). Si no hay datos → `neutral`.

> **Por qué importa para "lo genérico":** el análisis alimenta TODO lo de abajo.
> Si el LLM extrae pocos símbolos/objetos/acciones, la matriz de permutaciones
> no tiene material para cruzar y la generación cae a lo predecible.

---

## 2. Dirección visual — `GenreRouter` → `DesignBlueprint`

**Archivos:** `backend/core/use_cases/genre_router.py` (línea 423),
`backend/core/domain/design_blueprint.py` (línea 595).

- Corpus textual desde `genero` (peso doble), `temas`, `mood`, `imagenes_iconicas`,
  `situaciones`, `simbolos`, `epoca`.
- Puntúa 5 bloques literarios (`LiteraryBlock` A–E, diseño_blueprint.py línea 32)
  con keywords → elige ganador (`models/keywords` en `_GENRE_KEYWORDS`).
  Confianza = `mejor_score / total * 1.5`, cap 1.0.
- Determina `VisualTone` y `CompositionMode` (6 modos: centered_icon, text_over_art,
  art_bleeds_text, full_bleed, split_diptych, editorial_stamp) con
  sobrescrituras por keywords del corpus.
- `DataBlock` (sello editorial en la prenda: título/autor/subgénero).
- Fallback seguro: nunca lanza; análisis vacío → bloque C (ficción).

El `build_blueprint` se integra en `backend/core/use_cases/blueprint_integration.py`
y se inyecta en el prompt de ideas vía `_v57_section` (especificaciones v57:
zona de impresión, tipografía, espacio negativo, color de tela, díptico narrativo,
ancla estética).

---

## 3. Permutación — `NarrativeMatrix`

**Archivo:** `backend/core/use_cases/narrative_matrix.py` (clase línea 229).

Resuelve el problema raíz: *sin esto el LLM recibe ingredientes y hace lo más
predecible (personaje→retrato, símbolo→icono flotante)*. No hay incentivo a
cruzar elementos que "no deberían juntarse".

**6 ejes de cruce (generadores, línea 597):**

| Eje | Cruce | Rareza base |
|---|---|---|
| 1. personaje×objeto | personaje + objeto con carga simbólica | 0.30 si el objeto aparece en su descripción, **0.85 si no** |
| 2. frase×imagen | cita perturbadora + imagen más fuerte (la frase NO aparece como texto) | 0.80 |
| 3. escenario×tensión | lugar + conflicto que pasa ahí | 0.70 |
| 4. acción×técnica | verbo del libro + cómo se pintaría | 0.65 |
| 5. contraste temático | paradoja central hecha objeto visual | 0.75 |
| 6. símbolo×tendencia | símbolo del libro + tendencia visual actual (o técnica si no hay web) | 0.90 con web, 0.60 sin |

**Técnicas y tensiones por tono** (`_TECHNIQUES_BY_TONE`, `_TENSIONS_BY_TONE`,
línea 53): 8 tonos (oscuro, filosofico, romantico, humor, aventura, melancolico,
luminoso, neutral), cada uno con su pool. Antes había un solo pool oscuro/analógico
para todo → un libro infantil terminaba con grabado anatómico.

**Scoring (línea 195-202):**
```
score_total = rareza_score * 0.6 + visual_score * 0.4
```
Prioriza lo **raro** y lo **concretamente pintable** (visual_score alto =
objeto físico concreto; bajo = abstracto).

**`build()` (línea 580):** `max_seeds=20`, ordena por score, garantiza que los
primeros cubran **todos los ejes** (un representante de cada eje primero), luego
completa por score, shuffle ligero de la cola. `seed` opcional para reproducibilidad
en tests.

---

## 4. Selección — `PermutationSelector`

**Archivo:** `backend/core/use_cases/permutation_selector.py`.

Decide **cuáles** de las N semillas candidatas llegan a esta generación.
Todos los argumentos viven en `SelectionConfig` (línea 28):

| Argumento | Default | Qué hace |
|---|---|---|
| `n_ideas` | 15 | cuántas ideas se van a generar |
| `min_ejes` | 4 | mínimo de ejes distintos en la selección |
| `rareza_weight` | 0.55 | peso de rareza en el score final |
| `visual_weight` | 0.35 | peso de visual_score |
| `brief_boost` | 0.15 | boost a semillas que mencionan conceptos del brief |
| `diversity_penalty` | 0.20 | penalización al eje ya representado |
| `rotation_factor` | 0.25 | aleatorización (0=determinista, 1=aleatorio) |

**Comportamiento del score (línea 53):**
```
score = rareza*0.55 + visual*0.35
      + brief_boost * min(1, coincidencias/3)   # si el brief menciona conceptos de la seed
      - diversity_penalty * min(conteo_eje, 3)   # penaliza ejes ya representados
      + entropía_run * rotation_factor            # ruido reproducible por run_id
rango final: 0.0 – 1.5
```

**Entropía reproducible (línea 122):** `run_id` → `md5 → Random(h)` → un float de
ruido por seed. Mismo `run_id` = misma selección; distinto = selección rotada.
`more_ideas` usa `run_id = f"{book_id}_more"` para forzar rotación distinta
(gpu_worker.py línea 621).

**Selección en 2 pasadas:** primera cubre `min_ejes` ejes distintos; segunda
completa a `n_ideas` por score. Shuffle suave de la cola (mantiene top-4).

**Fallos tolerados:** si `NarrativeMatrix` o el selector fallan, `_seeds_section`
queda `None` y `generate_ideas` corre sin semillas (gpu_worker.py línea 330) —
no bloquea, pero pierde fuerza creativa.

---

## 5. Generación — `generate_ideas`

**Archivo:** `backend/infrastructure/ollama/__init__.py` (línea 703).

Se arma un prompt grande con estas secciones, en orden:

1. **`_tono_warning`** (línea 1193): tono real del libro (LUMINOSO / OSCURO / NEUTRO)
   y prohibiciones/permisos según tono (v58.8).
2. Prohibiciones absolutas (nombres abstractos, espejo/cristal, capuchas frente a
   luna, siluetas genéricas, etc.).
3. "Lo que sí produce MADWAYS" según tono.
4. Reglas de nombres (drop de colección, máx 4 palabras).
5. `composition_directive` + `_v57_section` (blueprint v57).
6. `brief_section` — prioridad absoluta; auto-brief adulto si aplica.
7. `research_section` — web research del libro.
8. `analysis_dict` — material del libro (recortado con topes: 8 temas, 10
   personajes, 12 situaciones, 16 frases, etc.).
9. `commercial_type_guide` — `_select_commercial_types` (línea 797): elige tipos
   de gráfico con potencial comercial **coherentes con el tono**.
10. `_seeds_block` — semillas de NarrativeMatrix + referencias visuales web +
    few-shots del teacher.
11. Filtro de calidad pre-generación + arquetipos compositivos (7, con regla de
    no repetir más de 2 por lote).
12. Fórmula obligatoria del campo `composicion` (proporciones %, jerarquía).
13. Estructura obligatoria de `prompt_en` (mín. 70 palabras para Flux).

**Pesos/argumentos de la llamada (línea 1352):**
- Lote 1: 8 ideas — `temperature=0.97`, `max_tokens=3200`, `num_ctx=14336`
  (si hay semillas) o `10240`, `max_retries=3`.
- Lote 2: 7 restantes — `temperature=0.85`, excluye los nombres del lote 1,
  `max_retries=2`.
- `system` = `build_creative_system(tono_dominante)` (línea 134): voz MADWAYS
  por tono + prohibiciones + "responder solo JSON".
- **Caché** por `content_hash`: un PDF ya analizado no se regenera.

**Validator** (`backend/infrastructure/validation/__init__.py`): repara JSON
(fences markdown → regex → cerrar truncamiento) y reintenta hasta `max_retries`.
`LLM_PARSE_RETRIES` env (default 3).

---

## 6. Variaciones y más ideas

**`handle_more_ideas`** (gpu_worker.py línea 576): nuevo lote de 15 con
`avoid_note` (nombres ya usados) + semillas rotadas (`run_id="{book_id}_more"`).

**`handle_variations`** (gpu_worker.py línea 679): N variaciones de UNA idea
elegida. Mantiene `fuente_narrativa`; cambia 4 ejes de ejecución: técnica,
encuadre, nivel de abstracción, paleta. `temperature=0.95` (ollama línea 1496).

---

## 7. Bucle de aprendizaje — Teachers

**Archivos:** `backend/infrastructure/gemini/__init__.py`,
`backend/infrastructure/self_teacher/__init__.py`.

- Tras generar ideas, se evalúan en background (asyncio.create_task) 3 dimensiones:
  *ideas* (5), *composición* (8) y *combinación* (2).
- **Ruteo (intensidad):** `detect_content_intensity` decide si evalúa
  GeminiTeacher (normal) o SelfTeacher (Ollama autocritica, cuando el contenido
  bloquearía los filtros de Gemini).
- **Umbral:** `GEMINI_SCORE_THRESHOLD=6.5` / `SELF_SCORE_THRESHOLD=6.5`.
  Si el score del lote < umbral, el teacher genera **few-shot examples** ideales
  (`GEMINI_MAX_EXAMPLES=8`) y la siguiente generación los inyecta en `_seeds_block`
  filtrados por género (`get_few_shots(..., genero=...)`).
- Resultado: el sistema "aprende" de sus propias malas cosechas sin pipeline retrain.

---

## 8. Mapa de knobs (dónde tocar cada cosa)

| Quiero... | Dónde |
|---|---|
| Más/mejores semillas | `narrative_matrix.py` — `max_seeds`, pools `_TECHNIQUES_BY_TONE`, pesos 0.6/0.4 |
| Más diversidad de ejes | `permutation_selector.py` — `min_ejes`, `diversity_penalty` |
| Menos repetición entre runs | `rotation_factor` (0.25) — subirlo mezcla más |
| Que el brief mande más | `brief_boost` (0.15) |
| Ideas más alocadas | `generate_ideas` — `temperature` (0.97/0.85), `rareza_weight` |
| Ideas más pintables/concretas | `visual_weight`, topes del `analysis_dict` |
| Que no repita conceptos | `exclude_nombres` del lote 2 + `avoid_note` de more_ideas |
| Ajustar el feedback de calidad | `.env` — `GEMINI_SCORE_THRESHOLD`, `GEMINI_MAX_EXAMPLES`, `GEMINI_TEACH_COOLDOWN` |
| Cambiar el modelo | `.env` — `OLLAMA_MODEL` (hoy `llama3.2:3b`; los prompts asumen 8b de contexto) |
| Contraste de tono del libro | `_analyze_chunk` JSON `tono_fragmento` + `TONE_BUCKETS` |

---

## 9. Diagnóstico: por qué está saliendo "genérico"

Causas probables por prioridad:

1. **Modelo pequeño** — `llama3.2:3b` con `num_ctx` forzado a 14k; las semillas
   y prohibiciones compiten por contexto. Un modelo 8b (para el que están
   escritos los prompts) suele seguir mejor las reglas de cruce.
2. **Semillas no llegan** — si `NarrativeMatrix` cae (análisis pobre), `generate_ideas`
   corre sin semillas y el LLM vuelve a lo predecible. Revisar log:
   "NarrativeMatrix: sin semillas".
3. **Poca señal de extracción** — pocos simbolos/objetos/acciones → ejes vacíos.
4. **Teacher aún sin ejemplos** — `GEMINI_TEACH_COOLDOWN` evita evaluar seguido;
   con 0 ejemplos el few-shot no existe. `GET /api/knowledge/status` →
   `gemini_teacher_examples: 0` hoy.
5. **El lote 2 (7 ideas) baja temperatura** a 0.85 y tiene menos retries →
   tiende a ser más conservador.