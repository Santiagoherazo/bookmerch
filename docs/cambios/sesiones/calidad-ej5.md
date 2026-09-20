# Sesión data-analyst — 2026-09-20 (EJ-5: calidad de ideas y prompts)

Rol: data-analyst — BookMerch.
Principios aplicados: espejos (siempre juntos), evidencia antes/después ejecutada
(no "dado por bueno"), sin mejoras sin métrica, sin editar código ni JSONs del repo.

---

## 1. Resumen ejecutivo

Se midió la calidad objetiva de las **48 ideas vigentes** de los 3 libros en estado
`done` (El jardín secreto, Harry Potter, Tempestades de acero), contraste contra la
**barra de los 21 ejemplos curados de Gemini** del orquestador, y se validó el caso
extremo **idea buena → diseño real** (refine → Flux).

Resultado: **el score objetivo agregado es 0.753** (vs 0.84 de la sesión anterior
en el caso fijo). El libro `El jardín secreto` está en nivel (0.821, 100% de ideas
con `prompt_en` ≥70 palabras); **Harry Potter (0.780) y Tempestades (0.646)
arrastran la media**: 0% de `prompt_en` ≥70 palabras y nombres copiados de los
ejemplos del prompt viejo del orquestador ("La Llave Olvidada", "El Umbral").

Dos defectos de espejo confirmados (los espejos NO están juntos):
1. **`uploads/gemini_examples.json` = 25 entradas, `orchestrator/uploads` = 21** (md5 `bac6d788` vs `1a69c28a`). El runtime del orquestador solo ve 21: faltan los 2 ejemplos de `refine_prompt` y los 2 de `research:flux_techniques` que sí existen en backend.
2. **`backend/infrastructure/ollama/__init__.py` y `orchestrator/infrastructure/ollama/__init__.py` divergentes**: el backend ya tiene el prompt nuevo ("regla de 3, NO hay ejemplos que copiar", v~1333), el orquestador sigue con el texto viejo que **nombra ejemplos concretos** ("La Llave Olvidada", "El Umbral", "La Pregunta") — y es **ese** el que se ejecuta en runtime.

Evidencia impactante del segundo defecto: **Harry Potter literalmente copió los nombres
de ejemplo del prompt viejo**: "La llave olvidada" ×3, "El Umbral" ×4, "La pregunta" ×1.
El modelo `llama3.2:3b` está copiando los nombres de ejemplo del orquestador en vez de
cruzarlos con el libro (el libro es de fantasía, no un libro de jardinería).

Además, se confirmó **degradación real en el paso refine→Flux**: la idea 2 de
`El jardín secreto` ("El Círculo de la Muerte") tenía un `prompt_en` en inglés bien
construido (etching, composición numérica, 529 chars) y su diseño real quedó
**"Un hombre de traje con una capa de nieve blanca y un reloj de pulsera…"** —
cliché prohibido "hombre de traje" reintroducido + mezcla ES/EN + nieve inventada.
El mismo patrón en `La línea que no se corta` ("Un hombre de traje de 30––0 años…").

---

## 2. Método y artefactos

- `GET http://localhost:9000/api/books` → 3 libros `done` (el puerto 9000 es el gateway;
  el 3000 es el frontend, mi confusión inicial).
- `GET /api/books/{uuid}/status` → análisis + ideas (usa los UUID completos; los
  prefijos cortos dan "Book not found").
- `GET /api/designs` → 14 diseños (4 done, 7 awaiting_approval, 2 error, 1 generating).
- `GET /api/technical-docs` → 5 docs del cerebro técnico (directiva ideas 9991 chars / refine 9252 chars).
- Artefacto local: `/tmp/opencode/ej5qa/ideas.json` (48 ideas), `analyze.py`, `metrics.py`.

Criterios de cada idea (rúbrica objetiva MADWAYS adaptada):
`nombre` ≤4 palabras · 1–2 palabras · técnicas concretas visibles · `fondo_blanco` ·
`sin texto` · composición con % numérico · referencia a artistas/refs · `prompt_en`
≥70 palabras · paleta ≥3 hex · `fuente_narrativa`. Score compuesto = promedio de 8 criterios.

## 3. Métricas actuales

### 3.1 Agregado (48 ideas, 3 libros)

| Métrica | Agregado | El jardín secreto (7) | Harry Potter (29) | Tempestades (12) |
|---|---|---|---|---|
| Score objetivo (0–1) | **0.753** | 0.821 | 0.780 | 0.646 |
| Ideas con score ≥7/8 | 14/48 (29%) | 4/7 | 10/29 | 0/12 |
| nombre ≤4 palabras | 35/48 (72.9%) | 71.4% | 89.7% | 33.3% |
| nombre 1–2 palabras | 12/48 (25%) | 0% | 41.4% | 0% |
| técnica concreta | 22/48 (45.8%) | 100% | 27.6% | 58.3% |
| fondo blanco | 25/48 (52.1%) | 100% | 20.7% | 100% |
| composición con % | 18/48 (37.5%) | 100% | 37.9% | 0% |
| artistas / refs léxicas | 0/48 (0%) | 0% | 0% | 0% |
| prompt_en ≥70 palabras | 7/48 (14.6%) | **100%** | 0% | 0% |
| paleta ≥3 hex | 48/48 (100%) | 100% | 100% | 100% |
| nombres duplicados | 6 | 0 | 3 ("el umbral", "la llave olvidada", "el gráfico") | 3 ("la línea que no se corta", "el corazón que late", "el muro que no se puede leer") |

Tamaño medio de paleta: 3.5 hex. Tipos dominantes: gráfico de tensión (12),
retrato entrañable (11), botánica narrativa (8).

### 3.2 Promedio de palabras en `prompt_en`

- Tempestades de acero: **42 palabras** (requisito ≥70).
- Harry Potter: **27 palabras**.
- El jardín secreto: **91 palabras** — el único que pasa la barra.

### 3.3 Contraste con la barra curada (orchestrator, 21 ejemplos)

Los 21 ejemplos del orquestador (11 `generate_ideas`, más composition/combination/
refine/research) están sistemáticamente en: **nombres 2–4 palabras** (0 con >4),
**`prompt_en` 92–117 palabras** (100% ≥70), fondo blanco (100%), composición con %
numérico o intervalo (100%), técnica concreta (100%), e incluyen `ideal_output` en
inglés fluido para refine (ej. streetwear 9.5/10).

La brecha real está en **3 ejes**: longitud de `prompt_en` (14.6% vs 100%), técnica
concreta (45.8% vs 100%), y composición con % (37.5% vs 100%).

---

## 4. Diagnóstico raíz

1. **Los espejos están rotos y el runtime usa la copia vieja.**
   El `backend/infrastructure/ollama/__init__.py` ya tiene el prompt nuevo
   ("CÓMO CONSTRUIR CADA IDEA, regla de 3, NO hay ejemplos que copiar", línea ~1333),
   pero el que **ejecuta** es el orquestador vía RPC :8500 →
   `orchestrator/infrastructure/ollama/__init__.py`, que conserva el texto viejo con
   nombres de ejemplo explícitos (líneas 1372–1377: "Libro de naturaleza/jardín:
   'La Llave Olvidada', 'Raíz Visible'… / Libro de terror: 'El Umbral'…").
   Prueba: las ideas de Harry Potter copian verbalmente esos nombres de ejemplo.
2. **`gemini_examples.json` sin sync (25 vs 21).** El orquestador (que genera) solo
   ve 21; los 2 ejemplos de `refine_prompt` y los 2 `research:flux_techniques` que
   están en backend **nunca llegan al refine real**. Esto explica parte de la
   degradación refine (ver §5).
3. **El refine degrada ideas buenas.** El paso refine→Flux reutiliza Ollama
   `llama3.2:3b` y **destruye** el `prompt_en` en inglés de la idea, reintroduciendo
   clichés ("hombre de traje") y mezcla ES/EN.

---

## 5. Evidencia E2E: idea buena → diseño real degradado

Idea 2 de `El jardín secreto` (`idea_index=2`, diseño `9f504dec` "El Círculo de la
Muerte"):

- `prompt_en` de la idea (generado): texto en inglés con etching, composición
  numérica y técnica concreta (529 chars). Correcto.
- `prompt_used` real del diseño:
  > "dramatic dark etching, single dominant subject centered, woodblock print
  > aesthetic, chiaroscuro lighting **Un hombre de traje con una capa de nieve
  > blanca y un reloj de pulsera en la mano** … composición espacial que ocupa el
  > **40% del canvas** … fondo blanco, DTG print ready…"

  → cliché prohibido "hombre de traje" reintroducido, nieve inventada, ESP/EN
  mezclado, contradicción "chiaroscuro/dark" vs "fondo blanco".

Idea 0 de Tempestades (`idea_index=0`, diseño `28a4e258` "La línea que no se corta"):

> "… **Un hombre de traje de 30––0 años** con una mirada intensa y una sonrisa
> cálida … paleta de colores es **±#3498db** …"

  → rango de edad malformado (`30––0`), hex corrupto (`±#3498db`), cliché de traje.
  Aun así, esta idea es de las que entregaron imagen válida (check manual del PNG,
  si bien es una silueta genérica).

Imágenes descargadas y verificadas como PNG 1024×1024:
`/tmp/opencode/ej5qa/design_9f504dec.png` (1.33 MB), `design_98153929.png`,
`design_905da4cd.png`.

---

## 6. TOP 5 mejoras priorizadas

Etiquetas: **[backend-dev]** = requiere cambiar `.py`/config; **[dataset]** = solo
escribir JSONs de few-shots / disparar regeneración (sin código).

| # | Prioridad | Qué | Etiqueta |
|---|---|---|---|
| 1 | P0 | **Sincronizar espejos (gemini_examples.json y ollama prompts) → el runtime debe usar los 25 ejemplos y el prompt nuevo.** Acción: copiar `uploads/gemini_examples.json` (25) y `backend/infrastructure/ollama/__init__.py` (v nuevo) a `orchestrator/uploads/` y `orchestrator/infrastructure/`. Quitar del texto del orquestador los nombres de ejemplo ("La Llave Olvidada", "El Umbral"…) ya que el modelo los copia verbatim. Regenerar Harry Potter + Tempestades tras esto. | **backend-dev** (mover espejos) + regeneración |
| 2 | P0 | **Regenerar Harry Potter y Tempestades de acero** (los 2 libros que siguen con ideas pre-fix: 0% ≥70w, 33–43% nombres largos, duplicados). Reusar el método de la sesión 2026-09-19 (force_regenerate) y medir el delta con la misma rúbrica. | **[dataset]** disparo + medición |
| 3 | P1 | **Añadir few-shots de `refine_prompt` + `research:flux_techniques` al orquestador** (ya existen en backend). Redactar ≥2 ejemplos refine/condición (eta: fundido del sujeto cuando la idea ya trae un prompt bueno en inglés — el refine debe **respetar** el `prompt_en` cuando está bien construido y solo normalizar ES→EN), p. ej. para "mapa fragmentado" y "botánica narrativa". | **[dataset]** (los 2 ya escritos se copian; añadir verificación) |
| 4 | P1 | **Prohibir clichés de "hombre de traje" en el refinador, síncrono a la barra de ejemplos.** Refuerzo de la directiva refine (backend + orquestador): si el `prompt_en` de la idea ya especifica sujeto/técnica/composición, el refine NO debe reescribirlo con un sujeto nuevo (hoy lo hace). Con zafa rápida: inyectar el `prompt_en` como instrucción de mayor prioridad dentro del refine. | **backend-dev** (prompt refine) + verificación |
| 5 | P2 | **Evaluar subir de `llama3.2:3b` a un modelo más capaz para ideas/refine**, o destinar el finetune que ya suma ejemplos. El gap de longitud (≥70w) no se cierra solo con few-shots (la sesión anterior ya lo dejó anotado: el 3b no alcanza la longitud). Opción sin costo de modelo: validación post-parse que reintente si `prompt_en` < 70w (mismo patrón que el `LlmResponseValidator`). | **backend-dev** (validación/reintento, primero; modelo, después) |

Notas de ejecución (importantes):
- **Solo escribir** `docs/…`, no tocar código/JSON del repo (excepto el espejo de sync
  de la mejora 1, que es copiar archivos — verificado que hoy están divergentes).
- Después de cada mejora, re-correr esta misma rúbrica (guardada en
  `/tmp/opencode/ej5qa/metrics.py`) y la barra de los 21 ejemplos.
- El gate del que depende todo es la **mejora 1**: ahora mismo el runtime ni ve los
  ejemplos de refine ni respeta el prompt nuevo del backend.

---

## 7. Historial de referencia

- Sesión 2026-09-19 (`2026-09-19-data-analyst.md`): del "antes" 0.742 al 0.84 en el
  caso fijo con few-shots; dejó anotado el gap de ≥70 palabras (sigue abierto).
- Baseline de esta sesión: 72.3% nombres ≤4 → hoy 72.9% agregado (parejo); pero el
  agregado general 0.753 baja por los 2 libros no regenerados.