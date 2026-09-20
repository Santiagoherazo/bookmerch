# BookMerch v58 — Fixes Completos

---

## A. PDF Analyzer
`backend/infrastructure/storage/__init__.py`

| # | Severidad | Fix |
|---|---|---|
| 1 | CRÍTICO | MAX_CHARS 15k → 60k (env `PDF_MAX_CHARS`) |
| 2 | CRÍTICO | Validación texto vacío — error claro si PDF es escaneo |
| 3 | ALTA | OCR fallback con pytesseract para PDFs escaneados |
| 4 | CRÍTICO | Sin límite de páginas — procesa el PDF completo |
| 5 | MEDIA | `_truncate` con 5 fragmentos distribuidos (era 3) |
| 6 | BAJA | Early-exit con flag explícito corregido |

---

## B. Gemini Teacher — Sistema de Destilación de Conocimiento
`backend/infrastructure/gemini/__init__.py` ← **NUEVO**

La mejora arquitectónica más importante de v58.

### Filosofía
El sistema es **100% open-source y funciona sin Gemini**. Gemini actúa como
"profesor" que evalúa las salidas de Ollama y genera ejemplos ideales que
se guardan como few-shot examples persistentes en disco.

**Ciclo de aprendizaje:**
```
1. Ollama genera ideas / refina prompt
2. GeminiTeacher evalúa calidad con gemini-2.0-flash-lite (barato, rápido)
3. Si score < 6.5 → Gemini genera la versión ideal con gemini-2.0-flash
4. El ejemplo se guarda en gemini_examples.json + tabla Postgres
5. La próxima llamada de Ollama recibe los mejores ejemplos como few-shot
   → Ollama aprende por demostración en cada generación
```

### Componentes
- **`GeminiExamplesDB`** — base de datos JSON en disco, sin dependencias
- **`GeminiTeacher`** — evalúa y enseña en dos dimensiones:
  - `evaluate_and_teach_ideas()` — evalúa las 15 ideas de generate_ideas
  - `evaluate_and_teach_refine()` — evalúa el prompt de Flux de refine_prompt
- **`get_few_shots()`** — retorna los mejores N ejemplos para inyectar en Ollama
- **Rate limiting** — no evalúa más de 1x cada 5 min por categoría (configurable)

### Integración en el pipeline
```
generate_ideas:
  → get_few_shots("generate_ideas", genero) → inyectar en prompt Ollama
  → [Ollama genera ideas]
  → asyncio.create_task(evaluate_and_teach_ideas(...))  ← background, non-blocking

refine_prompt:
  → get_refine_few_shots(idea_tipo, genero) → inyectar en prompt Ollama
  → [Ollama refina prompt]
  → asyncio.create_task(evaluate_and_teach_refine(...)) ← background, non-blocking
```

### Activar
```bash
# .env
GEMINI_API_KEY=tu_api_key_aqui
GEMINI_EVAL_MODEL=gemini-2.0-flash-lite   # scoring (barato)
GEMINI_TEACH_MODEL=gemini-2.0-flash       # generación ejemplos
GEMINI_SCORE_THRESHOLD=6.5                # bajo este score, Gemini enseña
GEMINI_MAX_EXAMPLES=8                     # ejemplos guardados por categoría
GEMINI_TEACH_COOLDOWN=300                 # segundos entre evaluaciones por género
```

### Sin API key
El sistema funciona exactamente igual. Los few-shots son array vacío.
No hay errores, no hay logs de advertencia — es un no-op transparente.

### Stats endpoint
```
GET /skills/gemini/teacher/stats
→ {"enabled": true, "stats": {"total_examples": 24, "by_category": {...}}}
```

---

## C. Internet en tiempo real — 3 puntos del pipeline
`backend/infrastructure/web_research/__init__.py`, `backend/worker/gpu_worker.py`

| Función | Cuándo | Qué busca |
|---|---|---|
| `research_visual_references()` | Antes de `generate_ideas` | Artistas, movimientos, técnicas para los temas del libro |
| `research_flux_techniques()` | Antes de `refine_prompt` | Técnicas de prompting para Flux por tipo de artwork |
| `research_design_trends()` | Junto con `research_book` | Tendencias de diseño 2025-2026 para la estética del libro |

Todas las búsquedas son **en el momento** — resultados frescos siempre.
Si DuckDuckGo falla, el pipeline continúa sin interrumpirse.

---

## D. Creatividad — Prompts y Negative
`backend/infrastructure/ollama/__init__.py`, `backend/infrastructure/skills/__init__.py`

- **refine_prompt** reescrito con estructura narrativa (Flux responde mejor a prosa que a keywords)
- **Negative prompt** extendido bloqueando clichés: hombre de traje, rayos de sol propaganda,
  obey-style, siluetas genéricas, corporate motivational poster
- **Sufijo genérico** `"trending streetwear design"` eliminado de `build_trend_prompt`

---

## E. Composición del Mockup
`backend/api/routers/mockup.py`, `backend/worker/gpu_worker.py`

- Zonas de artwork ampliadas (50% → 70-80% del torso)
- Frente: solo artwork. Reverso: artwork + texto editorial
- Título: 3.8% → 5.5% del canvas. Letter-spacing: `//16` → `//10`

---

## Archivos modificados / nuevos

```
backend/infrastructure/gemini/__init__.py       ← NUEVO — Gemini Teacher
backend/infrastructure/storage/__init__.py      ← fixes PDF
backend/infrastructure/web_research/__init__.py ← research en tiempo real
backend/infrastructure/ollama/__init__.py       ← few-shots + refine_prompt
backend/infrastructure/skills/__init__.py       ← negative_prompt
backend/api/routers/mockup.py                   ← composición mockup
backend/api/routers/skills.py                   ← stats endpoint
backend/worker/gpu_worker.py                    ← integración pipeline
backend/alembic/versions/0006_gemini_teacher.py ← NUEVA migración DB
backend/.env                                    ← vars Gemini Teacher
```

---

## F. Fine-Tuning Real de Ollama
`backend/infrastructure/gemini/__init__.py`, `backend/api/routers/skills.py`

### Pipeline completo automático

Cuando Gemini acumula suficientes ejemplos (default: 20), el sistema puede
crear un modelo Ollama fine-tuneado con esos ejemplos baked-in en los pesos.

```
Gemini acumula ejemplos en DB
         ↓
POST /api/skills/gemini/finetune/run
         ↓
1. Exporta JSONL (madways_training.jsonl)
2. Genera Modelfile con:
   - SYSTEM prompt con filosofía MADWAYS
   - Parámetros optimizados (temp=0.85, top_p=0.92, num_ctx=8192)
   - Los mejores 6 ejemplos baked-in como MESSAGE pairs
3. Llama a Ollama /api/create → crea madways-llama3
         ↓
POST /api/skills/gemini/finetune/activate
         ↓
madways-llama3 activo — ya no necesita few-shot en cada llamada
```

### Endpoints

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/skills/gemini/teacher/stats` | Estado del teacher + ejemplos |
| GET | `/api/skills/gemini/examples` | Lista ejemplos guardados |
| DELETE | `/api/skills/gemini/examples/{id}` | Eliminar ejemplo (curación manual) |
| GET | `/api/skills/gemini/finetune/status` | Cuántos ejemplos, si está listo |
| GET | `/api/skills/gemini/finetune/export` | Descargar JSONL del dataset |
| GET | `/api/skills/gemini/finetune/modelfile` | Preview del Modelfile |
| POST | `/api/skills/gemini/finetune/run` | **Ejecutar fine-tuning** |
| POST | `/api/skills/gemini/finetune/activate` | Activar modelo sin reiniciar |

### Flujo de maduración del sistema

```
Día 1-3:   Gemini evalúa → acumula ejemplos → Ollama mejora por few-shot
Día 4-7:   Se alcanzan 20 ejemplos → fine-tuning disponible
Semana 2:  madways-llama3 activo → calidad consistente sin depender de Gemini
Mes 2+:    Gemini sigue evaluando → nuevos ejemplos → re-fine-tuning periódico
```

Nota: `force=true` en el endpoint de run permite fine-tunear con menos de 20
ejemplos (útil para testing).

---

## G. Mode Collapse — "Figura encapuchada + luna" (v58.1)

### Síntoma reportado
Todos los diseños generados, sin importar el libro, convergían a la misma
composición: silueta/figura encapuchada de espaldas frente a una luna llena
o fuente de luz circular, en paleta blanco-negro. Además, subir el mismo
libro repetidamente devolvía siempre las mismas ideas.

### Causa raíz #1 — Caché de content_hash
`gpu_worker.py` cachea análisis e ideas por hash del PDF. Si subías el mismo
libro otra vez, el sistema devolvía las ideas ya generadas sin volver a
llamar al LLM — no había mode collapse real en ese caso, era literalmente
el mismo resultado guardado.

**Fix:** nuevo campo `force_regenerate` en `GpuJob`, propagado desde
`POST /api/books/{book_id}/analyze` con `{"force_regenerate": true}`.
Cuando está activo, ignora el caché aunque el hash coincida.

### Causa raíz #2 — "Hooded figure + moon" como arquetipo por defecto
Investigación confirmó que es uno de los clichés más comunes que Flux y
modelos similares generan ante prompts con temas oscuros/misteriosos —
el mismo problema de categoría que "hombre de traje + rayos de sol"
arreglado en la sección D, pero un arquetipo distinto.

El negative_prompt bloqueaba el primer cliché pero no este segundo.
Tampoco había nada forzando diversidad COMPOSITIVA real entre las 15 ideas
de un mismo lote — solo se evitaban nombres repetidos, no arquetipos visuales.

**Fix en 3 capas** (`infrastructure/ollama/__init__.py`, `infrastructure/skills/__init__.py`):

1. **Prohibición explícita** en el prompt de generate_ideas:
   bloquea "figura encapuchada/sombrero de espaldas + luna/sol/luz circular"
   como patrón compositivo, junto con silueta genérica, capa ondeante,
   y cualquier idea "que funcionaría igual para cualquier libro".

2. **Diversidad forzada entre las 15 ideas**: nueva sección que obliga a
   distribuir las ideas entre 7 arquetipos compositivos distintos
   (objeto solo, diagrama técnico, retrato específico, tipografía-arquitectura,
   tensión de dos elementos, escena comprimida, patrón/textura), con regla
   explícita de no repetir "figura humana + punto de luz" más de una vez por lote.

3. **Negative prompt extendido** en los 3 puntos donde se genera (ideas,
   refine_prompt, build_trend_prompt): bloqueo de `hooded figure facing moon`,
   `cloaked silhouette back view`, `robed mysterious figure`, `person standing
   before full moon`, `cape silhouette`, `dark fantasy stock silhouette`.

### Cómo regenerar un libro ya analizado con ideas distintas
```
POST /api/books/{book_id}/analyze
{"force_regenerate": true}
```
Esto vuelve a correr `analyze_book` + `generate_ideas` desde cero, ignorando
el resultado cacheado anterior. Combinado con los fixes de diversidad,
debería producir un set de ideas visualmente distinto cada vez.

Para variaciones rápidas sin re-analizar el libro completo, usar el endpoint
existente:
```
POST /api/books/{book_id}/more-ideas
```
que genera 15 ideas adicionales sin tocar el análisis cacheado.

### Archivos modificados
```
backend/core/domain/entities.py              ← campo force_regenerate en GpuJob
backend/core/use_cases/book_use_cases.py      ← TriggerAnalysisUseCase soporta force_regenerate
backend/api/routers/books.py                  ← endpoint /analyze acepta force_regenerate
backend/worker/gpu_worker.py                  ← honra force_regenerate, salta caché
backend/infrastructure/ollama/__init__.py     ← prohibiciones + diversidad forzada + negative extendido
backend/infrastructure/skills/__init__.py     ← negative extendido en build_trend_prompt
```

---

## H. Variaciones de Idea + Backup Completo de Aprendizaje (v58.2)

### H.1 — Sistema de variaciones por idea

**Problema:** el sistema generaba 15 ideas distintas pero no había forma de
pedir "dame 3 versiones de ESTA idea específica" — cada generación creaba
conceptos nuevos en vez de explorar variaciones de ejecución de un concepto
ya elegido.

**Fix:** nuevo flujo completo de variaciones.

```
POST /api/books/{book_id}/ideas/{idea_index}/variations
{"n_variations": 3}
```

El concepto narrativo (`fuente_narrativa`) se mantiene igual entre todas las
variaciones — lo que cambia es la ejecución visual, forzada a variar en 4 ejes:
- **Técnica**: etching, risograph, linocut, stippling, medical illustration, ink wash...
- **Encuadre**: ángulo, zoom, qué parte del elemento central se enfatiza
- **Abstracción**: una más literal, otra más simbólica, otra más detallada
- **Paleta**: distintas paletas dentro del mismo universo tonal del libro

Las variaciones se agregan a `book.ideas` y quedan disponibles para generar
diseño exactamente igual que cualquier idea normal.

**Componentes nuevos:**
```
backend/core/domain/entities.py
  → JobType.VARIATIONS
  → GpuJob.source_idea_index, GpuJob.n_variations

backend/core/ports/__init__.py
  → LlmPort.generate_variations() (nuevo método abstracto)

backend/infrastructure/ollama/__init__.py
  → OllamaLlmAdapter.generate_variations() — implementación completa

backend/worker/gpu_worker.py
  → handle_variations() — handler del job, sigue el patrón de handle_more_ideas
  → registrado en el dispatcher principal

backend/api/routers/books.py
  → POST /{book_id}/ideas/{idea_index}/variations
```

Las variaciones también pasan por Gemini Teacher (evaluación en background),
igual que las ideas normales — el aprendizaje cubre ambos flujos.

### H.2 — Backup completo incluyendo Gemini Teacher

**Problema:** `knowledge_sync.py` solo respaldaba `learned_styles/` (estilos
subidos manualmente) y objetos MinIO. Todo lo que Gemini Teacher había
aprendido (`gemini_examples.json`) NO estaba en el backup — si se perdía el
volumen de datos, el sistema volvía a cero en su curva de mejora.

**Fix:** el backup ahora incluye una sección `gemini_teacher/` organizada:

```
bm_knowledge_manual_20260619.zip
├── BM_MANIFEST.json              (incluye gemini_teacher_examples_count)
├── learned_styles/
│   ├── index.json
│   └── trends.json
├── gemini_teacher/                ← NUEVO
│   ├── examples_full.json         (todos los ejemplos, estructura completa)
│   ├── SUMMARY.txt                (resumen legible: categorías, scores promedio)
│   └── by_category/               (un archivo por categoría/género para inspección rápida)
│       ├── generate_ideas_filosofia.json
│       ├── refine_prompt_horror.json
│       └── ...
└── minio/
    └── (imágenes de referencia)
```

`restore_backup()` ahora restaura `gemini_teacher/examples_full.json`:
- **modo merge**: combina por categoría, evita duplicar ejemplos por `id`
- **modo overwrite**: reemplaza todo el archivo

`get_status()` y el resultado de `create_backup()` reportan
`gemini_teacher_examples_count` para visibilidad inmediata.

**Nota de diseño:** los artefactos de fine-tuning (`madways_training.jsonl`,
`Modelfile.madways`) no se incluyen por separado en el backup — son
regenerables 100% a partir de `gemini_examples.json`, que sí está respaldado.
Backupear los derivados sería redundante.

### Archivos modificados
```
backend/core/domain/entities.py               ← JobType.VARIATIONS, campos GpuJob
backend/core/ports/__init__.py                 ← generate_variations en LlmPort
backend/infrastructure/ollama/__init__.py      ← generate_variations() implementado
backend/worker/gpu_worker.py                   ← handle_variations() + dispatcher
backend/api/routers/books.py                   ← endpoint /ideas/{idx}/variations
backend/knowledge_sync.py                      ← backup/restore incluye gemini_teacher/
```

---

## I. Gemini enseña TODO el pipeline + Firmas falsas bloqueadas (v58.3)

### I.1 — Firmas falsas de "artista" en el artwork

**Síntoma:** algunos artworks salían con una firma cursiva en una esquina
(ej. "O. Telle Refascher") — Flux agrega esto como detalle falso de
autenticidad, y ningún negative_prompt lo bloqueaba explícitamente
(solo se bloqueaba "watermark", que es un concepto distinto).

**Fix:** agregado en los 5 puntos donde se genera negative_prompt:
```
artist signature, cursive signature, monogram, autograph,
hand-signed text/name, scribbled artist name, fake authenticity mark,
painter signature bottom right
```
Archivos: `ollama/__init__.py` (4 puntos: ejemplo de ideas, refine_prompt,
variations, fallback) y `skills/__init__.py` (build_trend_prompt).

### I.2 — Gemini Teacher ahora enseña composición, no solo concepto

**Síntoma reportado:** "1A en diseños pero pésimo en composiciones" — el
campo `composicion` de cada idea salía vago ("composición equilibrada",
"elementos distribuidos armoniosamente") sin proporciones reales, mientras
el concepto visual en sí (`elemento_central`, `prompt_en`) era bueno.

**Causa:** Gemini Teacher solo evaluaba el paquete completo de la idea
(`evaluate_and_teach_ideas`) y el prompt de Flux (`evaluate_and_teach_refine`).
Nunca evaluaba específicamente el campo `composicion` con un criterio propio
de "¿esto tiene proporciones accionables o es relleno?".

**Fix — nuevo método `evaluate_and_teach_composition()`:**
- Evalúa el campo `composicion` de las ideas con un criterio específico de
  director de arte: ¿especifica %, posición, jerarquía visual, espacio negativo?
- Si el score es bajo, Gemini genera ejemplos de composición ideal siguiendo
  una fórmula obligatoria:
  ```
  "[ELEMENTO PRINCIPAL] ocupa [%] del canvas, [posición exacta].
   [SECUNDARIO] ocupa [%] en [ubicación relativa].
   Jerarquía: [qué se ve primero/segundo/detalle].
   Espacio negativo: [%] como [función]."
  ```
- Los ejemplos se guardan en categoría `composition` (separada de
  `generate_ideas` y `refine_prompt`), filtrables por tipo de gráfico.

**Además, fix de base sin depender de Gemini:** el prompt de `generate_ideas`
ahora exige esta misma fórmula directamente — antes de que existan ejemplos
de Gemini, Ollama ya recibe la instrucción explícita de no ser vago.

**Inyección de few-shots:** `get_composition_few_shots()` se inyecta en
`generate_ideas` junto a los few-shots de ideas normales — Ollama ve
ejemplos reales de buena composición desde el primer prompt.

### I.3 — Gemini Teacher ahora evalúa el research en tiempo real

**Síntoma:** `research_visual_references()` y `research_flux_techniques()`
(que buscan en DuckDuckGo antes de generar ideas/refinar prompts) podían
traer resultados de SEO genérico sin sustancia técnica real, y no había
forma de que el sistema aprendiera a filtrar mejor con el tiempo.

**Fix — nuevo método `evaluate_and_teach_research()`:**
- Después de cada búsqueda, Gemini evalúa si los snippets obtenidos son
  útiles (nombres de artistas, técnicas concretas, movimientos reales) o
  ruido (marketing, listados de productos, SEO sin sustancia).
- Si son pobres, Gemini sugiere queries mejores, guardadas en categoría
  `research:visual_references` o `research:flux_techniques`.
- `get_research_few_shots()` inyecta esos criterios aprendidos en las
  siguientes búsquedas — el research mejora con el uso, igual que las ideas.

### Resumen — qué evalúa Gemini Teacher ahora (5 categorías)

| Categoría | Qué evalúa | Cuándo |
|---|---|---|
| `generate_ideas` | Las 15 ideas completas (originalidad, anclaje al libro) | Después de generar ideas |
| `composition` | El campo `composicion` específicamente (proporciones, jerarquía) | Después de generar ideas |
| `refine_prompt` | El prompt de Flux (técnica, narrativa, especificidad) | Después de refinar prompt |
| `research:visual_references` | Calidad de snippets de research antes de ideas | Durante research_visual_references |
| `research:flux_techniques` | Calidad de snippets de research antes de refinar | Durante research_flux_techniques |

Todas corren en background (`asyncio.create_task`) — no afectan latencia.
Todas respetan el cooldown de 5 min por categoría/género.
Todas se incluyen automáticamente en el backup (`knowledge_sync.py` itera
las categorías dinámicamente, sin necesitar cambios por cada categoría nueva).

### Archivos modificados
```
backend/infrastructure/ollama/__init__.py       ← firmas bloqueadas + fórmula de composición + few-shots
backend/infrastructure/skills/__init__.py       ← firmas bloqueadas en build_trend_prompt
backend/infrastructure/gemini/__init__.py       ← evaluate_and_teach_composition, evaluate_and_teach_research
backend/infrastructure/web_research/__init__.py ← integración de evaluación en research_visual_references/flux_techniques
backend/worker/gpu_worker.py                    ← tarea de evaluación de composición lanzada tras generate_ideas
```

---

## J. Aislamiento real de sesiones creativas por libro (v58.4)

### Síntoma reportado
Un libro de terror generaba diseños con estética/composición influenciada
por libros de finanzas o cualquier otro género previamente analizado —
"la IA está aprendiendo de diseños anteriores y los aplica a los nuevos,
no existen variaciones, deberían ser nuevos procesos creativos".

### Causa raíz — 2 bugs concretos en el filtrado de Gemini Teacher

**Bug 1 — `GeminiExamplesDB.get_best()` caía a categorías compartidas:**
```python
# ANTES (v58.3):
for key in [f"{category}:{genero}", f"{category}:general", f"{category}:"]:
```
Si no había ejemplos para el género exacto del libro actual, el sistema
caía automáticamente a `"general"` o string vacío — cajas **compartidas
por todos los libros sin match exacto**. Un libro de finanzas sin ejemplos
propios terminaba recibiendo few-shots guardados de cualquier otro género.

**Bug 2 — `get_composition_few_shots()` ignoraba el género por completo:**
```python
# ANTES (v58.3):
def get_composition_few_shots(self, idea_tipo: str = "", n: int = 2) -> str:
    examples = self._db.get_best("composition", genero="", n=n)  # ← género vacío SIEMPRE
```
La composición (proporciones, jerarquía visual) de **cualquier libro**
influenciaba la de **cualquier otro**, sin importar género. Este era el
canal de contaminación más directo — explica por qué un libro de terror
"contagiaba" composición a libros de temas completamente distintos.

**Bug 3 — `GeminiExamplesDB.add()` agrupaba género vacío en `'general'`:**
```python
# ANTES:
key = f"{example.category}:{example.genero or 'general'}"
```
Si el género no se detectaba bien al guardar un ejemplo, caía en la misma
caja compartida `general` — multiplicando el problema del Bug 1.

### Fix — aislamiento estricto por género normalizado

**`_normalize_genero()`** — nueva función que mapea variaciones de redacción
del MISMO género real a una macro-categoría estable ("terror psicológico",
"horror", "thriller psicológico" → todos `terror`), pero géneros genuinamente
distintos (terror vs finanzas) NUNCA caen en la misma categoría. Si un género
no matchea ningún patrón conocido, queda aislado en su propia categoría —
nunca cae a un cajón compartido tipo `general`.

**`get_best(strict=True)`** — ahora por defecto SOLO busca el género exacto
normalizado. Sin fallback a `general` ni a string vacío. Si un libro es el
primero de su género, sus ideas se generan 100% desde cero — sin contaminar
ni ser contaminado.

**`get_composition_few_shots(genero=...)`** — ahora recibe y filtra por
género real, igual que el resto de few-shots. Cerrado el canal de
contaminación más directo.

**`add()`** — usa la misma normalización al guardar, así lo que se guarda
y lo que se busca usan exactamente el mismo criterio.

### Trazabilidad — session_id explícito por análisis

Cada `handle_analyze()` ahora genera un `session_id` corto, logueado al
inicio de la sesión y junto al género usado para filtrar few-shots:
```
ANALYZE — job=xyz book=abc session=a1b2c3d4
Nueva sesión creativa independiente (session=a1b2c3d4) — sin contexto
de análisis previos de otros libros...
session=a1b2c3d4 — generando ideas para género='terror psicológico'
— few-shots (si existen) se filtran estrictamente por este género
```
Esto no cambia el comportamiento (la lógica de aislamiento ya está en los
fixes de arriba) — da visibilidad clara en logs de que cada libro corre
como sesión independiente y de qué género se usó para el filtrado.

### Lo que SÍ se mantiene (es intencional, no es el bug)
- **Aprendizaje de calidad por género**: dos libros de terror SÍ pueden
  compartir ejemplos de buena técnica/estructura entre sí — eso es
  aprendizaje legítimo de "qué hace bueno a un prompt de terror", no fuga
  de conceptos entre libros no relacionados.
- **`learned_style_id`**: el sistema donde el usuario elige manualmente
  un estilo de referencia para un diseño específico sigue funcionando
  igual — es una elección explícita del usuario, no contaminación automática.
- **`book.ideas` acumulativo**: more-ideas y variations siguen agregando
  a la misma lista del libro — eso es historial del MISMO libro, no
  contaminación entre libros distintos.

### Archivos modificados
```
backend/infrastructure/gemini/__init__.py  ← _normalize_genero, get_best(strict), add(), get_composition_few_shots(genero)
backend/infrastructure/ollama/__init__.py  ← pasa genero real a get_composition_few_shots
backend/worker/gpu_worker.py               ← session_id explícito + logging de aislamiento
```

---

## K. Gemini como instructor completo de Ollama + Manejo de Safety Filters (v58.5)

### K.1 — Manejo correcto de bloqueos por safety filter

**Síntoma:** libros con contenido fuerte (terror gráfico, temas adultos en
contexto literario legítimo) hacían que Gemini Teacher fallara silenciosamente
— `_gemini_chat()` solo devolvía string vacío sin distinguir "bloqueo de
safety" de "error de red" de "JSON inválido", y el sistema nunca avisaba qué
pasaba realmente.

**Fix — reescritura completa de `_gemini_chat`:**
- **`safetySettings` calibrados** (`GEMINI_SAFETY_THRESHOLD=BLOCK_ONLY_HIGH`
  por defecto): permite análisis editorial legítimo de violencia/temas
  oscuros que son normales en literatura, sin desactivar protecciones reales.
  Configurable vía `.env` (`BLOCK_NONE` a `BLOCK_LOW_AND_ABOVE`).
- **Detección explícita de bloqueo**: revisa `promptFeedback.blockReason` y
  `finishReason == "SAFETY"` ANTES de asumir que hay contenido en la respuesta
  — antes esto causaba un índice fuera de rango silencioso.
- **Reintento automático con marco editorial**: si Gemini bloquea, el sistema
  reintenta UNA vez envolviendo el prompt con contexto explícito ("esto es
  análisis editorial de una obra literaria publicada, no generación de
  contenido original explícito"). Resuelve la mayoría de falsos positivos.
- **`GeminiChatResult`**: nuevo tipo de retorno enriquecido (`ok`, `blocked`,
  `block_reason`, `block_categories`) en vez de solo string — cada método
  `evaluate_and_teach_*` ahora loguea explícitamente CUÁNDO y POR QUÉ
  categoría fue bloqueado, sin romper el pipeline (Ollama sigue generando
  normal, simplemente sin el refuerzo de Gemini para ese caso puntual).
- **`_gemini_chat_text()`**: wrapper de compatibilidad que mantiene la firma
  vieja (retorna string) para no romper callers existentes.

### K.2 — Gemini ahora enseña TODO el pipeline, no solo ideas/prompts/composición

El usuario pidió explícitamente: "que sea el instructor de Ollama... aprenda
sobre cada consulta de libro: su estilo, cómo extraer la información, y por
cada prompt que se genere para combinaciones de elementos del libro".

**Nuevo: `evaluate_and_teach_analysis()`** — evalúa la calidad de EXTRACCIÓN
narrativa de `analyze_book()` (personajes, símbolos, situaciones, frases
icónicas). Un análisis pobre tiene personajes genéricos ("el protagonista")
y símbolos vagos ("conflicto interno"); uno rico tiene detalle visual concreto
y citable. Si Ollama extrae de forma genérica, Gemini genera una guía de
extracción específica para ese género, guardada en categoría `analyze_book`.

Nota de safety por diseño: **solo se envía a Gemini el análisis YA EXTRAÍDO
por Ollama** (metadata estructurada), nunca el texto crudo del libro — reduce
drásticamente el riesgo de bloqueo, ya que personajes/símbolos resumidos
disparan safety filters con mucha menos frecuencia que pasajes literales.

**Nuevo: `evaluate_and_teach_combinations()`** — evalúa específicamente cómo
una idea COMBINA elementos narrativos del libro (personaje+símbolo,
escenario+objeto recurrente) para generar tensión visual nueva. Distinto de
evaluar el prompt final completo: este método se enfoca en el paso conceptual
intermedio de "qué se decidió combinar y si la combinación genera significado
real o es solo yuxtaposición sin relación". Guardado en categoría `combination`.

### K.3 — Resumen: las 7 categorías que Gemini Teacher evalúa ahora

| Categoría | Qué evalúa | Cuándo | Riesgo de safety block |
|---|---|---|---|
| `analyze_book` | Calidad de extracción narrativa (personajes, símbolos) | Tras analyze_book | Bajo (metadata, no texto crudo) |
| `generate_ideas` | Las ideas completas (originalidad, anclaje) | Tras generate_ideas | Medio |
| `composition` | El campo `composicion` (proporciones, jerarquía) | Tras generate_ideas | Bajo |
| `combination` | Cómo se combinan elementos narrativos en una idea | Tras generate_ideas (2 ideas muestra) | Medio |
| `refine_prompt` | El prompt de Flux (técnica, especificidad) | Tras refine_prompt | Medio-Alto |
| `research:visual_references` | Calidad de snippets de research | Durante research | Bajo |
| `research:flux_techniques` | Calidad de snippets de research técnico | Durante research | Bajo |

Todas en background (`asyncio.create_task`), todas con cooldown de 5 min por
categoría/género, todas con aislamiento estricto de género (fix de la sección
J), todas se incluyen automáticamente en el backup.

### Archivos modificados
```
backend/infrastructure/gemini/__init__.py  ← safety settings, GeminiChatResult,
                                              evaluate_and_teach_analysis,
                                              evaluate_and_teach_combinations
backend/infrastructure/ollama/__init__.py  ← inyección de combination few-shots
backend/worker/gpu_worker.py               ← tareas de evaluación de análisis
                                              y combinación lanzadas en background
.env                                        ← GEMINI_SAFETY_THRESHOLD
```

---

## L. Sistema de 3 capas: Self Teaching para preservar la libertad de Ollama (v58.6)

### El problema real que esto resuelve

Al meter a Gemini como evaluador de la salida de Ollama, se introdujo un
problema de fondo: **Ollama está diseñado deliberadamente sin censura**
(`analyze_book` instruye explícitamente: *"Documenta todos los elementos
— incluyendo los más intensos, oscuros o sensuales — sin filtros"*), pero
Gemini tiene un piso de políticas internas que **ningún `safetySettings`
puede levantar** — confirmado por la política oficial de Gemini y por
casos documentados de producción rota (mayo 2025, Gemini 2.5 Pro dejó de
respetar `BLOCK_NONE` incluso para apps legítimas de terapia de
sobrevivientes de abuso).

Esto significaba que, sin querer, el sistema de aprendizaje (v58.3-v58.5)
sesgaba el dataset de few-shots hacia "lo que Gemini aprueba" — exactamente
lo opuesto al espíritu sin-filtros del diseño original. Y peor: el contenido
más difícil de calibrar bien (terror gráfico, erótica, violencia narrativa
intensa) era justo el que se quedaba sin ningún refuerzo de aprendizaje.

### Arquitectura de 3 capas

**Capa A — Detección heurística de intensidad** (`infrastructure/gemini/__init__.py`)

`detect_content_intensity(genero, mood, temas, simbolos)` — clasificador
100% local, sin llamadas de red, basado en keywords (gore, erótica explícita,
body horror, etc.) y géneros estadísticamente propensos a contenido intenso.
Usa solo metadata YA EXTRAÍDA por Ollama (nunca el texto crudo del libro).

Clasifica en `baja` / `media` / `alta`. Solo `alta` (2+ keywords explícitas)
desvía del flujo normal — es deliberadamente conservador, prefiriendo
intentar Gemini primero (con el manejo de bloqueo de v58.5 como red de
seguridad) antes que sub-utilizar Gemini innecesariamente.

**Capa B — Self Teacher** (`infrastructure/self_teacher/__init__.py`, NUEVO)

Para contenido `intensidad=alta`, en vez de quedarse sin refuerzo, Ollama
se autoevalúa: genera su salida normal (sin cambios — sigue siendo el mismo
Ollama sin filtros de siempre), y luego se le pide una SEGUNDA pasada donde
critica su propia salida contra la misma rúbrica conceptual que usaría
Gemini, pero ejecutada 100% local. Si la auto-crítica detecta baja calidad,
genera una versión corregida que se guarda como ejemplo.

Comparte el mismo almacenamiento que Gemini Teacher (`gemini_examples.json`,
mismo backup) pero en categorías con sufijo `_self_taught` para distinguir
el origen — `generate_ideas_self_taught`, `refine_prompt_self_taught`.

**Capa C — Ruteo transparente** (`backend/worker/gpu_worker.py`)

En los dos puntos donde antes se llamaba directo a Gemini Teacher
(evaluación de ideas tras `generate_ideas`, evaluación de prompt tras
`refine_prompt`), ahora se ejecuta primero la Capa A y se rutea:
- `route_to_gemini=True` → flujo normal, Gemini Teacher como siempre
- `route_to_gemini=False` → Self Teacher, sin tocar la API de Gemini

Los few-shots de ambas fuentes se inyectan SIEMPRE combinados en los prompts
de Ollama (`_get_combined_refine_few_shots()` en `ollama/__init__.py`) — un
género que acumuló ejemplos self-taught los recibe igual que recibiría
ejemplos de Gemini, de forma transparente para el resto del pipeline.

### Bug preexistente corregido de paso

Al implementar el ruteo en `handle_generate`, se descubrió que la variable
`analysis` usada en `evaluate_and_teach_refine(genero=getattr(analysis,...))`
**nunca estuvo definida en ese scope** — `handle_generate` solo carga
`design`, no el `book` completo. Era un `NameError` latente que solo no
había explotado en producción si esa rama nunca se había ejecutado con
`refined.get("prompt")` truthy de cierta forma. Corregido cargando
`c.book_repo.find_by_id(design.book_id)` para obtener el género real.

### Transparencia y auditoría

`GET /api/skills/gemini/teacher/stats` ahora incluye `source_breakdown`:
```json
{
  "source_breakdown": {
    "gemini_teacher_examples": 34,
    "self_taught_examples": 9,
    "self_taught_percentage": 20.9
  }
}
```

`POST /api/skills/gemini/intensity-check` — prueba la clasificación de
intensidad sin correr una generación completa, para calibrar las keywords:
```json
// request
{"genero": "terror", "mood": "gore explícito", "temas": ["tortura", "venganza"]}
// response
{"intensidad": "alta", "route_to_gemini": false, "señales": ["keywords: ['gore', 'tortura']", "género_propenso: terror"]}
```

### Lo que NO cambia
- Ollama sigue generando exactamente igual — sin censura, sin cambios en
  `analyze_book`/`generate_ideas`/`refine_prompt`. El ruteo solo afecta
  QUIÉN evalúa la calidad después, nunca QUÉ genera Ollama.
- El manejo de bloqueo de safety de v58.5 (reintento con marco editorial)
  sigue activo como red de seguridad para el caso `intensidad=media`, donde
  sí se intenta Gemini primero.
- El backup (`knowledge_sync.py`) incluye automáticamente las categorías
  `_self_taught` sin cambios adicionales — itera dinámicamente todas las
  categorías existentes en `gemini_examples.json`.

### Archivos modificados / nuevos
```
backend/infrastructure/gemini/__init__.py        ← detect_content_intensity (Capa A)
backend/infrastructure/self_teacher/__init__.py  ← NUEVO — SelfTeacher completo (Capa B)
backend/infrastructure/ollama/__init__.py        ← _get_combined_refine_few_shots, inyección Self Teacher
backend/worker/gpu_worker.py                     ← ruteo Capa C en handle_analyze y handle_generate
backend/api/routers/skills.py                    ← source_breakdown en stats, endpoint intensity-check
```

---

## M. Consistencia total del sistema de 3 capas (v58.7)

### Qué faltaba

Tras v58.6, el ruteo Gemini Teacher ↔ Self Teacher solo cubría 2 de las 5
dimensiones evaluadas: `generate_ideas` y `refine_prompt`. Las otras 3
(`composition`, `combination`, `analyze_book`) seguían yendo siempre por
Gemini, sin alternativa para contenido de intensidad alta.

### Fix — extensión completa

**`SelfTeacher`** — 3 métodos nuevos, espejo exacto de sus equivalentes Gemini:
- `evaluate_and_teach_composition_self()` — auto-crítica de proporciones/jerarquía
- `evaluate_and_teach_combinations_self()` — auto-crítica de combinación narrativa
- `evaluate_and_teach_analysis_self()` — auto-crítica de extracción narrativa
  (solo evalúa metadata ya estructurada, igual que su par Gemini — nunca
  texto crudo del libro)

**`gpu_worker.py`** — los 5 puntos de evaluación ahora rutean consistentemente:
```
analyze_book   → evaluate_and_teach_analysis / _self
generate_ideas → evaluate_and_teach_ideas / _self
composition    → evaluate_and_teach_composition / _self
combination    → evaluate_and_teach_combinations / _self
refine_prompt  → evaluate_and_teach_refine / _self
```
Todos comparten la misma detección de intensidad (`_route_to_gemini`)
calculada una vez por sesión de análisis y reutilizada en los 4 puntos
que ocurren durante `handle_analyze` (análisis, ideas, composición,
combinación); `refine_prompt` (en `handle_generate`) calcula su propia
detección porque ocurre en un job distinto, en otro momento.

**`ollama/__init__.py`** — la inyección de few-shots de Self Teacher en
`generate_ideas` ahora cubre las 3 categorías (`generate_ideas`,
`composition`, `combination`), no solo ideas — antes solo se inyectaba
`generate_ideas_self_taught`, dejando huérfanos los ejemplos de composición
y combinación self-taught que sí se estaban guardando pero nunca se usaban.

### Auditoría extendida

`GET /api/skills/gemini/teacher/stats` → `source_breakdown.por_dimension`
desglosa Gemini vs Self Teacher por cada una de las 5 dimensiones:
```json
{
  "source_breakdown": {
    "gemini_teacher_examples": 41,
    "self_taught_examples": 12,
    "self_taught_percentage": 22.6,
    "por_dimension": {
      "generate_ideas":  {"gemini": 18, "self_taught": 6},
      "composition":     {"gemini": 9,  "self_taught": 2},
      "combination":     {"gemini": 7,  "self_taught": 3},
      "refine_prompt":   {"gemini": 5,  "self_taught": 1},
      "analyze_book":    {"gemini": 2,  "self_taught": 0}
    }
  }
}
```
Esto permite ver, por ejemplo, si la mayoría del contenido self-taught
viene de `generate_ideas` (sugiere libros con conceptos intensos) vs
`composition` (sugiere que el clasificador de intensidad podría estar
siendo demasiado agresivo, ya que composición rara vez debería bloquearse).

### Archivos modificados
```
backend/infrastructure/self_teacher/__init__.py  ← 3 métodos nuevos (composition/combination/analysis self)
backend/infrastructure/ollama/__init__.py        ← few-shots Self Teacher extendidos a 3 categorías
backend/api/routers/skills.py                    ← por_dimension en source_breakdown
```

(El ruteo en `gpu_worker.py` para estos 3 puntos ya estaba presente desde
una iteración anterior del archivo — esta sección documenta y completa las
piezas que faltaban para que el sistema fuera consistente de punta a punta.)
