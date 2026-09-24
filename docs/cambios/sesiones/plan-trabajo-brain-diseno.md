# Plan de trabajo — Cerebro creativo con criterio + diseño de la prenda

Sesión data-analyst + ingeniero de IA — 2026-09-20 (EJ-7 BRAIN · diseño).
Fuente: `brain-v2.md` (diagnóstico, idea_score, 8 ángulos, Capas A/B/C, espigas E1–E7)
+ verificación en código hoy + investigación web enfocada (fuentes citadas inline).

Contrato de esta ronda: INVESTIGACIÓN + PLAN. Sin tocar pipeline en vivo, backend/worker
ni `gemini_examples.json` hasta la fase que lo exige.

---

## 1. VISIÓN — 3 frentes, cómo encajan sin romper nada

El proyecto "cerebro creativo con criterio + diseño de la prenda" se organiza en **3 frentes**
que se atacan en ese orden lógico (entrada → cerebro → salida), pero con fases solapables
por propiedad de archivos (ver §3).

```
┌─ FRENTE 1 ───────────────────────────────────────────────────────────────┐
│ INPUT parametrizable  ·  hoy: client_brief (texto libre) + force_regenerate │
│ → brief ESTRUCTURADO: n_ideas, mood objetivo, paleta forzada, técnica       │
│   whitelist, ángulos deseados, veto de objetos, positions de salida         │
└───────────────┬────────────────────────────────────────────────────────────┘
                ▼
┌─ FRENTE 2 ───────────────────────────────────────────────────────────────┐
│ CEREBRO creativo-con-criterio  (brain-v2)                                    │
│  · ideas: proposer v2 (ángulo obligatorio) + fallback local                  │
│  · criterio: idea_score = creatividad(0–1) × cumplimiento(0–1)              │
│  · Capa A anti-parrot/diversidad (offline) · Capa C teacher angular          │
│  · única-fuente de gemini_examples (E5) ANTES de escribir ejemplos (E6)      │
└───────────────┬────────────────────────────────────────────────────────────┘
                ▼
┌─ FRENTE 3 ───────────────────────────────────────────────────────────────┐
│ DISEÑO de la prenda  ·  hoy: fija (frente=back_center sin texto,             │
│   reverso=full_back + texto editorial back_bottom)                           │
│ → posiciones reales DTG elegibles (chest/sleeve/hem), reverso independiente,│
│   variante inversa/espejo por posición, preview por posición                 │
└────────────────────────────────────────────────────────────────────────────┘
```

**Cómo no romper el flujo actual** (verificado en código):
- `GET/POST /api/books/{id}/analyze` (books.py:155) — `client_brief` ya existe en el
  contrato; el brief estructurado se agrega como **campos opcionales** (nunca cambia
  tipos existentes).  `frontend_vue/services/api.js:100` hoy solo manda
  `force_regenerate` → añadir campos al body, no cambiar endpoints.
- `GenerateRequest` (designs.py:88–90) ya parametriza `garment/style/
  learned_style_id/garment_color/trend_key`. El FRENTE 3 extiende cómo el **worker**
  usa esos para mockup (mockup.py `_place_artwork`), sin tocar el shape del request.
- `LayerCompositor` (layer_compositor.py) y `print.svg`/`palette.svg` (print_svg.py,
  color_profile.py) quedan como están: las posiciones nuevas son **parámetros** del
  compositor/mockup, no reescritura.
- Los 2 espejos de Ollama (backend ↔ orchestrator) se mantienen en sync por regla
  (AGENTS.md backend-dev #1): todo cambio va a ambos.

## 2. INVESTIGACIÓN — opciones por frente (con tradeoffs y recomendación)

### 2.1 FRENTE 1 — INPUT parametrizable

| # | Opción | Tradeoff | Recomendación |
|---|--------|----------|---------------|
| A | **Brief estructurado (JSON)**: `n_ideas=int`, `mood`, `paleta`, `tecnicas[]`, `angulos[]`, `vetos[]`, `positions[]` | + determinístico, validable, UI fácil (form) | **SÍ — base** (Fase 0) |
| B | `client_brief` ampliado en NLP libre, parsen Post-LLM | − frágil, no validable, el modelo lo ignora | No (solo como campo libre adicional) |
| C | Brief por "preset de colección" (MADWAYS genérico) | − no parametriza ideas individuales | Posible más tarde (F5) |

**Decisión diseño**: el brief estructurado se añade a `AnalyzeRequest` como `brief: BriefSpec`
(Optional) + `client_brief` sigue existiendo como texto libre para no romper tests/contrato.
Los `sticks`/`vetos` alimentan el prompt proposer v2 (§2.2) y la Capa A (veto = bloqueo de
tokens).

### 2.2 FRENTE 2 — CEREBRO (técnicas de generación creativa con criterio)

Investigación enfocada en "creativo pero con regla" — la literatura converge en tres
familias, todas ortogonales a nuestra Capa A/B/C:

| Família | Fuente clave | Qué aporta | Tradeoff | Uso en el plan |
|---------|--------------|-----------|----------|----------------|
| **Decodificación con restricciones / rejection sampling** | AWRS (arXiv 2504.05410); CARS (arXiv 2510.01902); GUARD (ICLR 2025) | generar "cumpliendo siempre la restricción" sin romper la distribución: muestrear → validar → reintentar | coste por rechazo | **Valida la Capa A como sampling**: en vez de aceptar la 1.ª idea, muestrear N ideas y elegir la que maximiza `idea_score` dentro del lote (F2) |
| **Decodificación anti-modo/no-generic (XTC)** | XTC (arXiv 2608.22758): excluye los top-tokens plausibles cuando el head está ambiguo → +11–15% Distinct-2, −27–47% repetición | concreto para Odyssey de "topofilia": favorece el "underdog" de la distribución | no es una regla de negocio; es diversidad cruda | Ataca el síntoma S1/S2 (copy de pocos tiros) sin tocar prompt (F2, opcional) |
| **Prompting divergente: personas / multi-view / CoT para diversidad** | Cambridge Design Science (multi-persona prompts, más diveridad); Harvard G.H.King (CoT reduce fijación + personas ordinarias cierran brecha y hasta superan humanos en diversidad); Spark Effect (multi-agentes + persona library: +4.1 puntos de diversidad 1–10) | "ángulo" = caso particular de persona/condición de disparo de interpretación | si no se controla, persona = cliché nuevo; cuesta texto de system | **Es la base del `ángulo` en brain-v2**: inyectar 1 condición de ángulo por idea (Capa B) es multi-view barato (1 call por idea, no 1 sistema por idea) |
| **Rejection-sampling con judge / best-of-K** | GUARD; LLM-as-judge (ver 2.4) | seleccionar top-K por `idea_score` imita respuesta alineada sin fine-tune | cuota doble (generar + juzgar) | F2: best-of-3 offline con judge local, cuando haya cuota usar Gemini solo como judge por lotes |

**Rúbricas de evaluación de ideas para merch/estampado**: el estado del arte (LLM-as-judge,
ver §2.4) recomienda: (1) rúbrica con anclas concretas, no adjetivos; (2) una dimensión por
judge; (3) judge distinto del generador; (4) calibración contra humanos la primera vez.
Consejo aplicado: la **rúbrica MADWAYS queda fija en el código** como `IDEA_RUBRIC_V1`
(solo cambia por versionado), el judge model es Gemini (distinto del Ollama generador), y
la primera calibración se hace con 20–30 pares etiquetados por el humano en la UI de
aprobación (estrellas) → medir acuerdo κ.

**Recomendación CEREBRO**: 
- F2: proposer v2 (ángulo por idea = multi-view barato) + **best-of-K offline con
  `idea_score`** (rejection sampling con restricción = Capa A como sampler). 
- Las familias AWRS/guarantee queda como upgrade opcional si el best-of-K no da el
  0-parrot objetivo; XTC solo si el problema residual fuese repetición lexical cruda
  (no lo esperamos tras Capa A+B).

### 2.3 FRENTE 3 — DISEÑO de la prenda (DTG real en posiciones)

Investigación sobre lineamientos reales DTG (Printify 2026, Live Ink, LSLONG, Printful,
DTF-DB): la espec correcta de una posición es **dimensión real en cm + referencia a un
landmark fijo (collar lateral/costura de hombro, NUNCA desde el dobladillo) + margen de
costuras + mirror-check + tolerancia ±5 mm** en el tech pack.

Requisito ajustado de las posiciones a implementar (paper-informed):

| Posición | Área imprimible (cm, adulto) | Referencia vertical | Regla ant-distorsión |
|----------|------------------------------|---------------------|----------------------|
| center_chest | 20–30 ancho; 10–15 cm centrado | 5–8/10–12 cm bajo costura de cuello | margen >1 cm a costura de sisa; legible a 3m |
| left_chest | 6–12 cm | 7–10 cm bajo cuello, centrado en pezón | ≤4×4" si texto |
| full_back | 25–35 ancho; 10–14 alto | 5–8 cm bajo cuello espalda | **mirror-check**: texto debe leerse desde atrás, no reflejado |
| back_upper | 10–15 ancho; 4–6 alto | 2–4 cm bajo cuello | texto 1–2 líneas, tracking amplio |
| sleeve | 6–10 ancho; hasta 40 alto (long) | 2–4 cm bajo costura de hombro | **espejo por brazo**; no más de 3–4 palabras vertical |
| hem/bottom | 3.5–5" alto | 1.5–2" desde dobladillo (¡no desde cuello!) | jamás acercar a dobladillo en tallas chicas |

Hoy el código ya tiene `PRINT_ZONES` en `design_blueprint.py:144` con 7 zonas (chest_center,
chest_left_pocket, full_back, back_upper, sleeve_left, collar_back, full_front), pero el
**mockup** (mockup.py `PositionLiteral=` "back_center|chest_left|full_back|center") solo usa
4 y **el frontend ni siquiera manda position** (`api.js:164` → `designMockupUrl(id,garment,color)`,
posición fija `back_center`). Convergencia: PRINT_ZONES es la fuente de verdad; F3 la
expone con los 5 sub-conjuntos DIY y la mapea a `mockup.py::_place_artwork` por
`garment`, añadiendo:
- variante **inversa/espejo** (flip_x) para back/sleeve (espejo del tech pack);
- **reverso independiente** (ComplentPlan ya genera `front_design` DIPTYCH docs; hoy el
  worker usa el MISMO artwork para frente y reverso — se parametriza para permitir que el
  reverso use el complemento, no una copia);
- **preview por posición elegible** (el mockup se regenera on-demand con `position=` y
  `mirror=` al elegir).

### 2.4 GESTIÓN de producto para pipelines LLM (A/B offline + evaluación sin labels)

Fuentes: AgentsCamp/llm-as-judge, Prefactor, Data AI Hub (LLM Evaluation Guide 2026),
Spotify Research (Profile-aware LLM-as-Judge), arXiv 2605.30568 (rubricas generadas sin
anotación humana).

Reglas que adoptamos al plan:
1. **Determinista primero**: anti-parrot/diversidad/prompt≥60w/background son chequeos
   de código (Capa A), no LLM. Solo lo que requiere semántica (ángulo, "solo este libro")
   usa judge (brain-v2 ya lo plantea).
2. **Corpus fijo A/B offline** (sin cuota): 3 libros ya analizados (libro_prueba,
   harrypotter, Tempestades) + 2 historiables de caché → 5 libros; las espigas se prueban
   ahí antes de subir a producción. Métricas sin labels humanos: dispersión de
   `elemento_central` (Jaccard+%angulo≠SIN_ANGULO), 0 parrots vs corpus few-shots,
   %prompts ≥60–70w, predictibilidad de `idea_score` (correlación con decisión humana
   en UI durante F2).
3. **Calibración mínima con humanos**: durante F1/F2 la UI de aprobación captura un
   "me gusta / no me gusta" por diseño → 20–30 anotaciones suficientes para medir κ del
   judge; κ≥0.6 ya da una métrica confiable.
4. **Feature flags `V2_*`** para que cada espiga sea reversible sin deploy destructivo
   (env var, no DB): `V2_BRIEF`, `V2_ANGLE`, `V2_IDEA_SCORE`, `V2_POSITIONS`,
   `V2_TEACHER_ANGULAR`, `V2_UNICA_FUENTE`.

**Recomendación gestión**: el A/B se corre como **job offline** (CLI, no endpoint) en cada
fase: `python -m feat.brain.eval --corpus=5 --flag=V2_ANGLE` → tabla de métricas commitada.
Nada de A/B online hasta que F2 cierre con 0 parrots (el A/B online con usuario expuesto
está prohibido mientras haya topofilia conocida).

## 3. PLAN EN FASES (1–2 semanas c/u, hitos medibles)

Encadenamiento: F0 (contrato) → F1 (criterio medible) → F2 (cerebro creativo) → F3 (prenda)
→ F4 (única-fuente + teacher angular). F0–F3 no tocan `gemini_examples.json`;
**F4 es la única fase que los sincroniza y recién ahí se escriben ejemplos** (E5→E6).

| Fase | Objetivo | Tareas | Agente(s) | Depende de | Riesgo | Criterio de aceptación (medible) |
|------|----------|--------|-----------|-----------|--------|----------------------------------|
| **F0 — I/O mapping + brief estructurado** | Definir contrato formal de entrada/salida de ideas (brief estructurado + salida ampliada: `angulo`, `tension`, `idea_score` opcionales) y dejarlo en la API sin cambiar contract actual | 1) `brief: BriefSpec` opcional en AnalyzeRequest 2) campo `angulo`/`tension` en DesignIdea (defaults vacíos) 3) validación Pydantic 4) tests de contrato 5) doc `docs/arquitectura/api.md` | backend-dev + data-analyst + qa | — | Cambio de contrato | POST analyze con brief vacío ⭐ comportamiento idéntico (regresión todos los tests); con brief completo persiste `angulo≠""`; 0 endpoints removidos |
| **F1 — Capa A activa como post-filtro (idea_score)** | Aplicar las 8 reglas + `idea_score` como filtro de ideas previo a la iteración de UX (sin tocar issue generation) | 1) `idea_score()` en domain 2) endpoint read-only `/api/v2/ideas/criterio` 3) UI muestra score+breakdown 4) capture feedback humano | data-analyst + backend-dev + frontend-dev + ux/ui | F0 | Falsos positivos (bloquear algo bueno) | %parrots detectados ≥80% (medido vs corpus few-shots fijo en los 5 libros); 0 ideas válidas bloqueadas (revisión 20 ideas); kappa 0%→target κ≥0.6 con 20–30 anotaciones |
| **F2 — Proposer v2 + best-of-K offline (ángulos)** | Cerebro creativo: prompt v2 con ángulo obligatorio, best-of-3 por `idea_score`, fallback local | 1) prompt proposer v2 copiable (§ brain-v2 Capa B) 2) rotación de ángulos por lote (8 ángulos) 3) best-of-K con `idea_score` 4) A/B offline 5 libros | data-analyst + backend-dev + qa | F1 | Topofilia residual, cuota | **0 parrots** (≥0.55) en corpus 5 libros; Δ dispersión `elemento_central` ≥ +0.15 vs F1; %ideas con `angulo∈canon` ≥60%; %prompts ≥60w ≥80% |
| **F3 — Prenda: posiciones + reverso + espejo + preview** | Mockup parametrizado por posición elegible (DTG real), reverso independiente, variante espejo para back/sleeve | 1) `PositionLiteral` ampliado (chest_left, sleeve, hem) 2) `_place_artwork` por garment+position 3) `mirror=`/`invert=` 4) UI: selector de posición + preview on-select 5) tech pack actualizado (coordenadas desde landmark) | backend-dev + frontend-dev + ui/ux + qa | F1 | Mockup inconsistente, cap anticuada | 5 posiciones × 4 garments renderizan mockup válido; preview refleja la posición elegida en <5 s; tech pack con coordenadas desde collar/costura (no dobladillo) |
| **F4 — Única-fuente + teacher angular (Capa C)** | Converger gemini_examples (single source), teacher evalúa ángulo, guarda loser→winner; ruteo 429/SAFETY | 1) E5: única-fuente (backend + orchestrator apuntan al MISMO file/volumen) 2) sync 36 vs 30 → 1 archivo, idempotente 3) teacher evalúa `angulo` 4) forma loser→winner 5) ruteo 429 (brain-v2: self_teacher local) | data-analyst + backend-dev + qa | F0–F3 | **Desincronía real del prod** (el más riesgoso), safety/429 | 1 md5 en runtime y orquestador; 0 divergencia en 24 h; teacher puntua ángulo de ideas reales; %fail-open silencioso=0 (logging); 50% de teach calls en 429 van a self-teacher local |
| **F5 (opcional, 2 sem)** — Reducir cuota con rejection/fine-tune | Kendall por cuota: best-of-K empieza a depender de Gemini cuando hay cuota; fine-tune ollama con par loser→winner de F4 | 1) dataset de F4 2) Modelfile con IntellAx fine-tune (2 workers ya lo dejan "finetune_ready") 3) si mejora idea_score en corpus → activar | data-analyst | F4 | VRAM/modelo local débil | Fine-tune propio ≥ base local en al menos 3 de los 5 libros (Δ idea_score ≥ +0.05); cuota Gemini baja de usos/día en ≥30% |

### Hitos (fechas tentativas, semana corrida)
- M0 (fin semana 1): F0 cerrado — contrato aceptado por todos y tests pasan.
- M1 (fin semana 3): F1+F2 en **A/B offline** sobre los 5 libros con 0 parrots y dispersión ≥+0.15.
- M2 (fin semana 5): F3 cierra — preview por posición funcionando en UI.
- M3 (fin semana 6): F4 converge archivos (única-fuente) y teacher angular en 429 → falback local.
- M4 (fin semana 8): F5 si decide la espiga de cuota; sino, M3 es el cierre funcional.

## 4. GESTIÓN — A/B offline, flags, delegación, "done"

### 4.1 A/B offline (corpus fijo de 5 libros)
- Corpus: `libro_prueba`, `harrypotter`, `Tempestades` (PDF reales en uploads) + 2 libros
  de caché ya analizados → 5. Regla: cualquier cambio de prompt/filtro se evalúa primero
  como CLI offline (métricas §2.4) y se commitan los números en `docs/evals/`. No A/B
  online hasta F1/F2 cerradas.
- Métricas de éxito por fase (resumen): dispersión de `elemento_central` (Jaccard media) ↑;
  **0 parrots** (sim ≥0.55 vs gemini_examples); %prompts ≥60w ↑; predictibilidad
  `idea_score` (correlación o κ con humano) ≥0.6.

### 4.2 Feature flags y reversibilidad
Cada espiga es `V2_*` env + test de toggle: `V2_BRIEF`, `V2_ANGLE`, `V2_IDEA_SCORE`,
`V2_POSITIONS`, `V2_TEACHER_ANGULAR`, `V2_UNICA_FUENTE`. Flip-off = comportamiento de
pre-fase con un env var; ninguno toca DB en los F0–F3 (todo en memoria/JSON de diseño).
Flag de "función" ≠ cambia contrato: si apaga V2_BRIEF, la API sigue aceptando el body
pero ignora los campos (contract no cambia).

### 4.3 Orden de delegación (propiedad de archivos)
1. backend-dev: domain/entities + schemas + validación (F0), Capa A como use_case (F1),
   prompt proposer v2 en los 2 espejos (F2), mockup positions (F3), única-fuente (F4).
2. data-analyst: rúbrica/umbrales, medición A/B offline, seed of few-shots nuevos.
3. frontend-dev + ux/ui: formulario de brief (F0), UI de score (F1), selector posición/
   espejo/preview (F3).
4. qa: tests de contrato y regresión POR FASE (gate para cerrar cada fase).
Nada de `gemini_examples.json` toca backend-dev hasta que F4 marca "única-fuente ok"
(regla de oro).

### 4.4 Definición de "done" por fase
Una fase está "done" cuando: (a) criterio de aceptación de la fila arriba medido en el
corpus offline; (b) `pytest` del backend pasa; (c) los 2 espejos Ollama quedan idénticos
(`diff`); (d) QA firmó el script de regresión de contrato; (e) la doc `docs/arquitectura/*`
refleja el cambio y (f) el feature flag se deja **off por defecto si no gana el A/B** (nunca
se activa en prod sin el reporte).

### 4.5 Qué NO se toca hasta cuándo
- **`gemini_examples.json` (36 vs 30, divergencia activa)**: ninguna fase lo escribe;
  solo F4 lo sincroniza (única-fuente) y luego recién ahí se agregan ejemplos nuevos.
- **contrato ya desplegado** (`frontend_vue/services/api.js`): F0 solo agrega campos
  opcionales; F3 no cambia endpoints de mockup, agrega query params.
- **backend/worker/gpu_worker.py**: capas de llama (LayerCompositor/ColorProfile/materiales)
  ya implementan todo; el cambio de mockup se hace vía mockup.py + api.routers, sin
  reescribir el worker.

## 5. ESCENARIO DE RIESGO (tabla de riesgo e mitigación)

| # | Riesgo | Impacto | Prob | Mitigación | Dónde se mitiga |
|---|--------|---------|------|------------|-----------------|
| R1 | Cuota Gemini 429 (falla-open actual) + SAFETY bloqueo | Teacher no puntúa/rutea → no aprende | ALTA | ruteo `ruta_teacher` (brain-v2: intensidad alta/429/cooldown→self-teacher local); sampling offline sin cuota | F4 + Capa A |
| R2 | Modelo local débil (llama3.2:3b en .env) | topofilia, no "ángulo" → se cae de la cota | ALTA | best-of-K con `idea_score`; inject de ángulos por idea (no depende de que el modelo "invente"); verbosidad NA | F2 |
| R3 | Divergencia de gemini_examples (36 vs 30) se amplía | teacher enseña a 2 archivos → deuda/calidad | ALTA | única-fuente (F4); congélase hasta F4 (no sync manual) | F4 |
| R4 | Cambios de contrato rompen frontend/API | regresión de UX | MEDIA | campos opcionales (F0), test de contrato (qa), flags `V2_*` | F0–F3 |
| R5 | GPU/VRAM (RTX 4050, swap Ollama↔Flux) | OOM durante análisis + ideas + mockups | MEDIA | samplings offline en la máquina sin cargar Flux; num_ctx fijo ya en 12288 (ollama:1421); no A/B durante trabajos heavy | F1–F4 |
| R6 | Judge con bias / no predecible | idea_score poco fiable | MEDIA | rúbrica fija `IDEA_RUBRIC_V1` con anclas; judge separado (Gemini) del generador (Ollama); calibración κ; § rule determinista primero | F1–F2 |

## 6. PRESUPUESTO DE TIEMPO Y PRIMER HITO CONCRETO (2–3 semanas)

Horizonte 2–3 semanas de trabajo con el equipo:

- Semana 1: F0 (contrato I/O + brief estructurado) + arranque F1 (Capa A como use_case y
  medición offline).
- Semana 2–3: F1 cierra (idea_score, UI, captura feedback) y F2 arranca (proposer v2 +
  best-of-K). Si F1 ya dio 0 parrots en el corpus → se levanta feature flag en staging y
  se hace el A/B online controlado en un libro.
- **PRIMER HITO CONCRETO (semana 1, gate de todo el plan)**: *F0 cerrado* —
  `AnalyzeRequest` acepta `brief` estructurado completo, `DesignIdea` incluye `angulo` y
  `tension` (defaults). Criterio: pytest de contrato pasa, 0 campos removidos, regresión
  de `libro_prueba` idéntica (12/16 ideas, ver `2026-09-19.md`), y document quieto en
  `docs/arquitectura/api.md`. Es LA pieza que desbloquea F1–F3 y vale la inversión
  porque encripta las decisiones (brief, angulo, idea_score) en el contrato y no en prompts.

Presupuesto de esfuerzo (dev-días): F0≈3, F1≈4, F2≈6, F3≈5, F4≈4 → **≈22 dev-días** en
8 semanas calendario (equipo paralelo), con el A/B offline intachable desde la semana 2.