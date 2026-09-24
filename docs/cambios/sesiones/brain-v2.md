# Brain v2 — CEREBRO CREATIVO CON CRITERIO (diseño)

Sesión data-analyst + ingeniero de IA — 2026-09-20 (EJ-7 BRAIN). Investigación +
diseño; SIN tocar pipeline en vivo ni `gemini_examples.json` (2 workers
desincronizados: backend 36 ejemplos md5 `a34abb4b` vs orquestador 30 md5
`7a208b99` → tocar agrava la deuda). Diseño resiliente a quedar solo con Ollama
local (`llama3.2:3b`) bajo cuota Gemini en 429.

Evidencia base: lectura del código runtime (`orchestrator/infrastructure/ollama`,
`gemini`, `self_teacher`, `backend/worker/gpu_worker.py`, `narrative_matrix.py`,
`permutation_selector.py`) + **prototipo offline ejecutado** (`capa_a.py`, sección 5).

---

## 1. DIAGNÓSTICO — de dónde sale la personalidad de una idea y dónde se pierde

### 1.1 Inputs del prompt actual de generate_ideas (en orden de precedencia)

| # | Input | Origen (código) | Qué decide hoy |
|---|-------|-----------------|----------------|
| 1 | `build_creative_system(tono_dominante)` | análisis multi-fragmento | voz estética por tono (oscuro/romántico/luminoso/humor…) |
| 2 | `_tono_warning` (LUMINOSO/OSCURO/NEUTRO) | análisis | semáforo de registro permitido |
| 3 | PROHIBICIONES ABSOLUTAS | constante | anti-cliché (hombre de traje, luna, capa, silueta genérica, "símbolo flotando") |
| 4 | `analysis_dict` (JSON crudo) | análisis | temas, mood, personajes, escenarios, `simbolos`, `frases_iconicas`, `imagenes_iconicas`, `acciones`, `situaciones` — **ancla factual**, no giro |
| 5 | `_seeds_block` | NarrativeMatrix + PermutationSelector + few-shots Gemini/Self + composición + combinación + refs web | cruces forzados + ejemplos a "replicar en calidad" |
| 6 | `composition_directive` + `_v57_section` | blueprint (composites) | modo compositivo (centered_icon/split_diptych/…), zona de impresión, tipografía, color de tela |
| 7 | `commercial_type_guide` | selector | tipos comerciales permitidos |
| 8 | `_technical_guide` | cerebro técnico | viabilidad de producción |
| 9 | `exclude_note` | lote 2 | nombres ya generados (repetición) |
| — | temperatura 0.97 (lote1) / 0.85 (lote2) | — | aleatoriedad bruta, no intención |

Campos de salida: `nombre, tipo, descripcion, elemento_central, composicion,
fuente_narrativa, paleta, prompt_en, negative_prompt`.

**El puente análisis→idea** (fuente_narrativa + elemento_central + técnica →
prompt_en) existe pero está sin dirección: entrega anclas factuales (objetos del
libro) y un campo `fuente_narrativa` que documenta **de dónde sale** el objeto,
no **desde qué ángulo se lo mira**.

### 1.2 Dónde se pierde la creatividad hoy (síntomas medidos)

**S1 — Topofilia por few-shots (parroting literal).** Corpus chico (30 runtime; solo
6 con nombre en `generate_ideas:novela`) + modelo 8B débil → los ejemplos se
convierten en **plantillas a copiar**, no en nivel de referencia. Medido con el
prototipo:

- `Tempestades_de_acero` (libro de guerra): **3/4 ideas con parroting ≥0.89**
  (`'llave que brota'`×2 → 0.99/0.89, `'cámara del fuego'` → 0.98) contra ejemplos
  de un libro de jardín. El libro de guerra "hereda" el universo del ejemplo.
- `libro_prueba`: 5 ideas a bloqueo (0.59–1.00); **10/18 citan 'llave', 5 'raíces'**
  (topofilia de "Llave que Brota").
- `harrypotter` → "Rey del Reino de las Sombras": parroting **de registro** (estilo
  épico-fantástico imitado de la familia de ejemplos) sin copia literal.

**S2 — El naming guide se fuga al nombre.** Los arquetipos del prompt
("botánica narrativa", "gráfico de tensión", "retrato entrañable") caen al campo
TIPO y el modelo los antepone como nombre: `'_botánica narrativa_ con llave de
hierro oxidado'`, `'gráfico de tensión con diagrama anatómico'` (viola R3 del
detector EJ-7).

**S3 — No existe el ÁNGULO como dato.** El prompt pide "detalle que resitúa el
significado" pero no pide una **perspectiva distinta de lectura**. Clasificación
del prototipo sobre ideas reales: `harrypotter` **9/12 `SIN_ANGULO`**,
`libro_prueba` 7/18, `Tempestades` 3/4. Sin ángulo, la creatividad se reduce a
reordenar objetos del dump.

**S4 — El teacher evalúa prompt, no giro.** Rúbrica de score (gemini:585–599):
originalidad / especificidad / potencial comercial / calidad del prompt_en. No mide
ángulo ni "solo este libro lo produciría". Una idea 6.5–7 con cumplimiento perfecto
y giro cero pasa el umbral (6.5) → se guarda como ejemplo → **contamina el corpus
con más topofilia**.

**S5 — La matriz de semillas no gobierna el giro.** `NarrativeMatrix` cruza 6 ejes
(personaje×objeto, frase×imagen…) y `PermutationSelector` prioriza
`rareza×visual`, pero su `run_entropy` (rotation 0.25) rota semillas entre runs SIN
garantizar cobertura de ángulos dentro del lote. El 8B las ejecuta literal o las ignora.

**S6 — Colapso de contexto.** `num_ctx=14336` con seeds; el 8B no sostiene la
directiva de diversidad bajo 15 semillas + 5+4 few-shots + dump → recae en el
camino de menor esfuerzo (copiar el ejemplo con el elemento pegado).

**S7 — 2 workers, 2 archivos, deuda creciente** (36 vs 30; divergencia creciente).

### 1.3 Conclusión del diagnóstico

La creatividad está **secuestrada por la facilidad topofílica**: el modelo copia el
ejemplo (S1), usa el tipo como nombre (S2), y nadie exige un giro (S3). El teacher
refuerza la topofilia (S4) porque mide cumplimiento, no creatividad. El puente
análisis→idea produce anclas pero no giros. Todas las piezas pesadas (semillas,
blueprint, cerebro técnico) existen y son **ortogonales** al problema: ni lo
bloquean ni lo ayudan.

---

## 2. SPLIT CREATIVIDAD / CRITERIO + `idea_score`

### 2.1 Definición

- **CREATIVIDAD = diversidad de ÁNGULO/PERSPECTIVA.** Cada idea cuenta el material
  del libro desde **un giro distinto** (visible en el prompt_en, no solo en el
  nombre). Inventario de 8 ángulos:
  1. **OBJETO_COTIDIANO→EMBLEMA** — un objeto común del libro elevado a ícono
     (con cariño/escala ceremonial).
  2. **ANACRONISMO** — el objeto en una época/técnica que no le corresponde
     ("la llave como grabado geométrico del siglo XVII").
  3. **METAFORA_MATERIAL** — el significado expresado por la materia del objeto
     (el óxido, la costura, la tinta) en vez de por escena.
  4. **CONTRASTE_ESCALA** — micro/macro vs escala real (la llave como edificio).
  5. **SUBVERSION_CLICHE** — el cliché del género se invierte (la llave que NO abre).
  6. **FIGURA_OCULTA** — un rostro/figura emerge del patrón o del objeto.
  7. **BIFURCACION_TEMPORAL** — dos momentos del libro se cruzan en una imagen.
  8. **MICRO_EXTRAÑO** — el detalle microscópico/extraño que recompensa mirar de cerca.

- **CRITERIO = 8 reglas evaluables** (detector EJ-7, complementadas):
  1. `prompt_en` ≥ 60 palabras (barra; objetivo 70).
  2. Nombre ≤ 4 palabras.
  3. Nombre ≠ su propio tipo (anti-genérico).
  4. Fondo blanco puro DTG (`white background` en prompt; no-black).
  5. Composición explícita con `%` + posición + jerarquía (3m → 30cm).
  6. Paleta controlada (2–4 hex).
  7. Técnica en whitelist (crosshatch/engraving/risograph/linocut/woodcut/
     stippling/medical ink/ink wash/screen-print halftone/…).
  8. Anti-parroting: similitud vs corpus few-shots < 0.55 (n-gramas/embeddings).

### 2.2 Score único

```
idea_score = creatividad(0–1) × cumplimiento(0–1)
```

- `cumplimiento` = fracción de reglas 1–8 (8/8 = 1.0).
- `creatividad` = `angulo_score × diversidad_lote`, con
  `angulo_score`=1 ángulo canónico (o documentado), 0.5 `SIN_ANGULO` con tensión
  explícita, 0.2 sin giro; `diversidad_lote` = 1 − Jaccard(elemento_central vs el
  mejor elemento ya visto del lote).

Pseudocódigo (mismo DSL del pipeline, sin LLM):

```python
def idea_score(idea, vistos, corpus):
    cumpl = sum([
        len(idea.prompt_en.split()) >= 60,                  # R1
        len(idea.nombre.split()) <= 4,                      # R2
        not idea.nombre.lower().startswith(idea.tipo.lower().split()[0]),  # R3
        "white background" in idea.prompt_en.lower(),       # R4
        any(c.isdigit() for c in idea.composicion) and "%" in idea.composicion, # R5
        2 <= len(idea.paleta) <= 4,                         # R6
        any(t in idea.prompt_en.lower() for t in WHITELIST_TECNICAS),  # R7
        parroting(idea, corpus) < 0.55,                     # R8
    ])
    angulo = detectar_angulo(idea)           # heurística lexical (capa.proto)
    div    = 1 - jaccard(elem(idea), mejor_elem(vistos))
    creat  = (1.0 if angulo else 0.2) * div
    return {"idea_score": creat * cumpl/8, "creatividad": creat, "cumplimiento": cumpl/8}
```

### 2.3 Uso en pipeline y UI

- **Dedup/prune EJ-7**: descartar si `cumplimiento < 0.75` O `creatividad < 0.35`
  (reemplaza el filtro por score 1–10 del teacher).
- **Umbral del teacher**: `SCORE_THRESHOLD=6.5` (Gemini) → `idea_score < 0.55` =
  "enseñar". Mismo criterio local self-teacher.
- **UI**: mostrar `idea_score` (0–1) con breakdown `creatividad / cumplimiento` —
  el usuario ve POR QUÉ baja una idea.

---

## 3. MECANISMO "CRITERIO PROPIO" EN 3 CAPAS

### 3.1 CAPA A — offline, sin LLM (resiliente por construcción)

Objetivo: aplicar las 8 reglas de criterio ANTES de cualquier LLM, barato y
determinista. 3 sub-módulos:

**(a) Bloqueo de parroting (n-gramas + normalización).** Contra el corpus de
few-shots curados del runtime (`teacher.get_few_shots` / `gemini_examples.json`).

```python
# -- capa_a/parroting.py ---------------------------------------------
def parroting_score(idea, corpus) -> float:
    """0-1 similitud vs el mejor ejemplo del corpus (nombre+elem+prompt)."""
    mejor = max(corpus, key=lambda r: _sim(idea, r))
    return _sim(idea, mejor)

def _sim(idea, ref) -> float:
    n = jaccard(tok(idea.nombre), tok(ref.nombre))
    e = jaccard(tok(idea.elemento_central), tok(ref.elemento))
    p = overlap(ng(idea.prompt_en,3), ng(ref.prompt,3))   # n-gramas 3
    return 0.45*n + 0.35*e + 0.20*p

def bloquear(idea, corpus, UMBRAL=0.55):
    s = parroting_score(idea, corpus)
    return s >= UMBRAL, s
```

- **UMBRAL 0.55** calibrado en el prototipo: sobre `libro_prueba` 18 ideas marca 5
  parrots reales (0.59–1.00) y 0 falsos positivos; sobre `harrypotter` 0 parrots
  (correcto — sus nombres son genéricos, no copias). Con 0.50 subiría a 6 con
  riesgo de marear `'llave que abre una puerta mágica'`, semánticamente cercana
  pero no copia → **dejar 0.55**.
- **Falsos positivos residuales**: ideas que tocan el MISMO objeto del libro que un
  ejemplo (ej `harrypotter` "la llave") — mitigación: comparar también el
  `angulo`/`tension`; si el ángulo difiere, no es parrot aunque elem coincida
  (mismo objeto distinto giro = creatividad, no topofilia).
- **Embeddings**: opcional, `sentence_transformers` local (p.ej. `paraphrase-multilingual-MiniLM`)
  como segunda señal para variaciones parafraseadas; costo ~50 MB modelo, sin
  cuota. El n-gram es el default (cero dependencias).

**Endpoint sugerido** (API backend, read-only):
```
GET /api/v2/ideas/criterio?book_id={id}
→ por idea: {"idea_score":0.42, "cumplimiento":0.625, "creatividad":0.67,
             "reglas":{1:1,...,8:0}, "parroting":0.61, "angulo":"SIN_ANGULO"}
```

**(b) Diversity dentro del lote.** Evita 2 ideas del mismo objeto/giro:

```python
def diversity_lote(ideas) -> float:
    pares = [(a,b) for a in ideas for b in ideas if a is not b]
    return mean(1 - max(jaccard(elem(a),elem(b)), jaccard(tok(a.prompt_en), tok(b.prompt_en)))
                for a,b in pares)     # 1=variado, 0=todo igual
```

Medido en el prototipo: `Tempestades` 0.65, `harrypotter` 0.67, `libro_prueba`
0.66 — números medios **engañan**: la dispersión está inflada por prompts largos
distintos aunque el **elemento central se repite** (`llave`×10 en libro_prueba).
Por eso `diversidad_lote` usa elemento_central, no prompt.

**(c) 8 ángulos programáticos que se injertan en el prompt.** Sin LLM: el pipeline
rota la consigna de ángulo en el `_seeds_block` (una por idea), forzando cobertura:

```python
ANGULOS_INYECTABLES = {
  "OBJETO_COTIDIANO→EMBLEMA":  "Eleva un objeto cotidiano del libro a ícono ceremonial (escala, luz, aislamiento). No es adorno: es el objeto como pieza de culto.",
  "ANACRONISMO":               "Muestra el objeto en una época/técnica que no le corresponde (grabado sXVII, lámina médica, cartografía) — el anacronismo es el giro.",
  "METAFORA_MATERIAL":         "El significado se expresa por la MATERIA del objeto (óxido, costura, tinta, desgaste), no por una escena.",
  "CONTRASTE_ESCALA":          "Cambia la escala del objeto (micro o macro) contra algo de escala conocida — la escala es el punto.",
  "SUBVERSION_CLICHE":         "Invierte el cliché del género: la llave que NO abre, el umbral que no se cruza, la pregunta sin respuesta.",
  "FIGURA_OCULTA":             "Un rostro/figura emerge del patrón, la textura o el interior del objeto — se ve de lejos como patrón, de cerca como figura.",
  "BIFURCACION_TEMPORAL":      "Cruza dos momentos del libro en una sola imagen (díptico antes/después, el mismo objeto en dos estados).",
  "MICRO_EXTRAÑO":             "El detalle microscópico/extraño del objeto es el protagonista; recompensa mirar de cerca.",
}

def consigna_angulo(idea_index, lote) -> str:
    a = list(ANGULOS_INYECTABLES)[idea_index % len(ANGULOS_INYECTABLES)]
    return f"[ÁNGULO OBLIGATORIO #{idea_index+1}]: {ANGULOS_INYECTABLES[a]}"
```

El prototipo `capa_a.py` ya clasifica las ideas reales contra estos ángulos
(heurística léxica) y reporta la distribución — sirve también para medir la
topofilia por giro.

### 3.2 CAPA B — proposer v2 (1 call Gemini con cuota; fallback local)

Comportamiento: si hay cuota (no-429), hacer el call con el system de proposer v2;
si el call falla/429/timeout al primer intento → **fallback inmediato a Ollama
local con el MISMO prompt v2** (resiliencia sin degradar la consigna, solo baja la
capacidad del ejecutor). Nunca dos Gemini calls por idea.

**PROMPT FINAL COMPLETO (copiable como `generate_ideas` system del proposer v2):**

```
Eres el director creativo de MADWAYS — merch literario con filosofía LIVE DIFFERENT.
Tu trabajo: para un libro específico, generar N ideas que solo ESE libro podría
haber producido. Débil = cualquier centro comercial; fuerte = un lector lo reconoce
a 3 metros y un fan encuentra el giro a 30 cm.

━━━ CREATIVIDAD: ÁNGULO OBLIGATORIO ━━━
Cada idea debe mirar el material desde UN ÁNGULO distinto (uno por idea, sin
repetir dentro del lote). Ángulos válidos:
  OBJETO_COTIDIANO→EMBLEMA · ANACRONISMO · METAFORA_MATERIAL · CONTRASTE_ESCALA
  · SUBVERSION_CLICHE · FIGURA_OCULTA · BIFURCACION_TEMPORAL · MICRO_EXTRAÑO
Declara el ángulo en el campo "angulo" (una de esas 8 etiquetas). Si una idea puede
generarse sin ángulo (objeto del libro + técnica, sin giro), es genérica — descártala.

━━━ TEST "SOLO ESTE LIBRO" (aplica a cada idea) ━━━
1) ¿El nombre depende de un objeto/frase/personaje ESPECÍFICO de este libro?
   Si cambiás de género y el nombre sigue funcionando → genérico, descártala.
2) ¿El elemento_central cruza 2+ elementos que solo coexisten aquí?
   (personaje×objeto, escenario×frase, objeto×momento). Una sola referencia no basta.
3) ¿El giro (angulo) es distinto a los ya emitidos en este mismo lote? Sí → va; no → cámbialo.

━━━ CRITERIO (obligatorio en todas las ideas) ━━━
- nombre: máx 4 palabras, drop de colección; NO igual a tu propio "tipo".
- prompt_en: prosa narrativa ≥70 palabras: SUJETO con técnica de ilustración
  concreta (crosshatch engraving, risograph grain, linocut, woodcut, stippling,
  medical ink, ink wash, screen-print halftone) + COMPOSICIÓN con % explícitos y
  posición + el ÁNGULO explícito en la descripción + "isolated graphic
  composition, pure white background, DTG print ready, high contrast".
- composicion: [ELEMENTO PRINCIPAL] ocupa [%]% en [posición] · jerarquía
  (se ve X a 3m, Y en 2º plano, detalle Z a 30cm) · espacio negativo [%]%.
- paleta: 2-4 hex.
- tension: 1 frase: por qué sorprende/completa esta idea.

━━━ PROHIBIDO ━━━
clichés del género (silueta encapuchada, luna llena, hombre de traje, símbolo
flotante), copy directo de ejemplos de referencia (reformula el GIRO, no el objeto),
nombre = tipo, texto/letras en el artwork, fondos que no sean blanco puro.

Responde SOLO con array JSON de N objetos:
[
  {
    "nombre": "máx 4 palabras, drop de colección",
    "tipo": "categoría creativa específica de ESTA idea",
    "angulo": "UNA de las 8 etiquetas de ángulo — la que rige esta idea",
    "elemento_central": "objeto con técnica e ilustración concretas, cruce de 2+ elementos del libro",
    "tension": "1 frase — el giro que genera sorpresa/detalle",
    "composicion": "[PRINCIPAL] ocupa [%]% en [posición]. Jerarquía: X a 3m / Y a 30cm. Espacio negativo [%]%.",
    "paleta": ["#hex1","#hex2","#hex3"],
    "prompt_en": "prosa narrativa ≥70 palabras con el ángulo explícito, técnica, composición %, specs",
    "negative_prompt": "text, letters, ..."
  }
]
```

Cambios clave vs hoy: campo `angulo` obligatorio, `tension` explícito, test
"Solo este libro" en consigna (no solo prohibiciones), anti-copy de ejemplos
(reformular el giro, no el objeto) y cobertura de ángulos por lote (PJ rotación
determinista de la sección 3.1c).

**Endpoint**:
```
POST /api/v2/ideas/propose
  body: {"book_id": "...", "n": 8, "angulos": ["OBJETO_COTIDIANO→EMBLEMA","ANACRONISMO",...]}
  → 200: {"ideas":[...]}   (aplica idea_score + prune antes de persistir)
  → 502 con header status "degraded": corpus = réponse local (fallback Ollama)
```

### 3.3 CAPA C — retroalimentación loser→winner (teacher evalúa el ÁNGULO)

El teacher deja de evaluar "el prompt" y evalúa `idea_score` con peso en el
ángulo. Formato nuevo de dato para enseñar QUÉ GIRO NO repetir:

```json
{
  "id": "...", "category": "generate_ideas:novela",
  "input_context": "gén=novela, mood=..., libro=...",
  "ollama_output": "idea_perdedora (prompt_en <70w, sin angulo, o copia)",
  "ideal_output": "idea_ganadora con 'angulo' explícito distinto",
  "loser_failure": "SE REPITE un giro ya usado / SIN_ANGULO / PARROT de ejemplo",
  "winner_angulo": "FIGURA_OCULTA",
  "score_before": 4.0, "score_after": 8.5,
  "genero": "novela", "tipo": "...", "created_at": 1760000000
}
```

- Cada ejemplo guardado lleva un par `loser_failure → winner_angulo`; al inyectar
  los few-shots (Capa A/B leen el corpus), se inyectan los `loser_failure` como
  **anti-examples** ("NO repitas: nombre genérico, ángulo SIN_ANGULO, copia del
  ejemplo X") junto al winner. Es el mecanismo "loser→winner".
- **Priorización por cuota (429)**: regla de ruteo del teacher:

```python
def ruta_teacher(intensity, last_429, quota_budget) -> str:
    if not GEMINI_API_KEY:              return "self_teacher_local"
    if intensity == "alta":             return "self_teacher_local"   # ya rutea hoy
    if quota_budget <= 0:               return "self_teacher_local"   # presupuesto agotado
    if hace_429_reciente(last_429, T=90): return "self_teacher_local" # backoff tras 429
    return "gemini_teacher"             # 1 call, cooldown basado en 429 dinámico
```

- El **self-teacher local** evalúa con la MISMA rúbrica de `idea_score` (reglas 1–8
  + ángulo), sin pedir a Gemini nada; su refinamiento solo rotúa de ángulo y
  reescribe prompt ≥70w. Guarda ejemplo con `genero` igual (DB compartida,
  categorías `_self_taught`) — ya existe `evaluate_and_teach_ideas_self`;
  se le añade el campo `angulo`.
- **Modelo de cuota**: `GEMINI_SCORE_THRESHOLD=6.5` baja la prioridad de las
  llamadas de refine (menos críticas que enseñar una idea fallida); si el
  presupuesto semanal (p.ej. 400k chars eval) llega al 80%, solo se enseñan
  `idea_score < 0.35` (las peores), jamás refine.

---

## 4. PLAN EN ESPIGAS (reversible, A/B offline contra 5 libros ya analizados)

Corpus fijo de A/B: `libro_prueba`, `harrypotter`, `Tempestades` + 2 libros
históricos de caché (todos `done`, sin re-analyze). Métricas por espiga:
dispersión de elemento_central (Jaccard media), % parrots bloqueados, % prompts
≥70w, predictibilidad del score (correlación `idea_score` ↔ score Gemini cuando
haya cuota).

| Espiga | Cambio (100% reversible) | Toca `gemini_examples.json`? | Riesgo | Valor | Métrica de éxito |
|--------|--------------------------|------------------------------|--------|-------|------------------|
| **E1** | **Capa A offline** como job de evaluación read-only (endpoint `/api/v2/ideas/criterio` + reporte). Sin tocar runtime. | NO | Bajo | Alto | % parrots detectados sobre los 5 libros; dispersión de elemento_central reportada (hoy 0.65–0.67 engañoso: `llave`×10) |
| **E2** | **`idea_score` calculado y expuesto** en la UI junto a cada idea (read-only, no cambia orden). | NO | Bajo | Medio | El usuario ve score y breakdown; correlación con juicio humano |
| **E3** | **Proposer v2 + ángulos inyectables** en `generate_ideas` (Capa B con fallback local). A/B: mismo libro, lote v2 vs lote v1, offline. | NO | Medio | Alto | dispersión elemento_central ↑ ≥0.15; 0 parrots ≥0.55; %prompts ≥70w ↑ ≥20pp |
| **E4** | **Rotación determinista de semillas por ángulo** (3.1c) + diversity dentro del lote en el prune EJ-7. | NO | Medio | Alto | # pares duplicados (elem overlap) = 0; cobertura de ≥4 ángulos distintos por lote |
| **E5** | **ÚNICA-FUENTE de `gemini_examples.json`** (single writer; orquestador como source of truth; backend lee por RPC/volume). | Sí, de fondo (arquitectura) | Alto | Alto | 1 archivo, 1 md5; stats API == file |
| **E6** | **Solo tras E5**: sync + 2-3 ejemplos nuevos con `winner_angulo`/`loser_failure` (Capa C). | **SÍ — único punto de escritura del plan** | Medio | Alto | % de ideas etiquetadas con ángulo ↑; teacher guarda loser→winner; 0 ejemplos PARROT nuevos |
| **E7** | Ruteo teacher por cuota (429-aware) + self-teacher con rúbrica idea_score. | No (lee DB) | Medio | Bajo-medio | % fail-open documentado = 0 silenciosos; reduce calls en 429 |

**Orden por riesgo/valor**: E1 (gratis, informa) → E3 (golpe creativo) → E4
(diversidad real) → E5/E6 (deporte deuda) → E7 (resiliencia de cuota). E2 es un
sub-producto de E1 que conviene activar temprano porque la UI lo pide.

**Reversibilidad**: cada espiga es un flag (env o feature toggle: `V2_ANGLES=on`,
`V2_IDEA_SCORE=on`, `V2_TEACHER_429_ROUTING=on`); revertir = apagar el flag, sin
migraciones destructivas. E5 es la única con impacto persistente de datos
(confluencia de archivos) y por eso va al final.

---

## 5. PROTOTIPO OFFLINE (ejecutado, sin cuota)
Script: `/tmp/opencode/brain/capa_a.py` — corre SUS 8 REGLAS sin LLM sobre los 3
libros YA analizados y reporta parrots + angle-diversity. Uso:

```bash
python3 /tmp/opencode/brain/capa_a.py \
  /tmp/opencode/brain/books_live.json \
  /home/santiago/Proyectos/bookmerch/orchestrator/uploads/gemini_examples.json
```

Salida ejecutada HOY (resumen):

**Tempestades_de_acero (4 ideas, guerra, tono oscuro)**
- Parrots vs few-shots: ✓ Capa A habría bloqueado **3/4**: `'llave que brota'`×2
  (0.99 / 0.89) y `'cámara del fuego'` (0.98) → todos contra ejemplos de `novela`
  (libro de jardín) — **un libro de guerra copiando el universo de un libro de
  jardín**. Solo `'voz de la noche'` (0.19) pasa.
- Angle-diversity media: 0.65; ángulos: {SIN_ANGULO: 3, ANACRONICO: 1}; topofilia:
  {raíces: 2, llave: 2, hogar: 1}.

**harrypotter (12 ideas)**
- ✓ 0 parrots (nombres genéricos tipo-guía, no copias literales).
- Angle-diversity: 0.67; ángulos: **{SIN_ANGULO: 9}** de 12 → confirma S3 (la
  mitad+ del lote sin giro). `'Rey del Reino de las Sombras'` = parroting de
  registro, no literal (0.06) — el detector léxico no lo ve; lo captura la regla
  "Solo este libro" de la Capa B.

**libro_prueba (18 ideas)**
- ⚠ Capa A habría bloqueado 5: `'Llave que Brota'`×2 (1.00/0.96), `'Cámara del
  Fuego'`×2 (1.00), `'botánica narrativa con llave de hierro oxidado'` (0.59,
  nombre=tipo + elem=ref copiado).
- Angle-diversity: 0.66; ángulos: {FIGURA_OCULTA: 6, ANACRONICO: 4, SIN_ANGULO: 7,
  HERRAMIENTA_MEMORIA: 1}; topofilia: {**llave: 10**, raíces: 5, lápiz: 3, puerta: 3}.

**Conclusiones del prototipo** (validan el diseño):
1. El umbral 0.55 de parroting **no produce falsos positivos** en los 3 libros;
   bloquea 8 parrots totales (3 en Tempestades + 5 en libro_prueba).
2. La angle-diversity media (0.65–0.67) **no es confiable** como única métrica:
   inflada por prompts largos; la topofilia por elemento_central (`llave`×10)
   es la señal real → usar Jaccard(elemento_central) + %por-ángulo, no la media
   de prompts.
3. La clasificación por ángulos es viable con heurística léxica para Capa A;
   calibra el inventario (mover 'HERRAMIENTA_MEMORIA' a 'METAFORA_MATERIAL' si
   conviene unificar).

---

## TOP 3 — mayor impacto/riesgo

1. **E3 — Proposer v2 con ángulos obligatorios** (Capa B, fallback local):
   ataca la causa raíz (S1/S2/S3) introduciendo el campo `angulo` + test
   "Solo este libro" en la consigna. Impacto directo en creatividad; riesgo bajo
   (reversible por flag; fallback local si 429).
2. **E4 — Diversidad real dentro del lote + rotación de ángulos en el prune**:
   mata los duplicados de elemento_central (el `llave`×10 de libro_prueba y los
   2 pares de Tempestades) y obliga cobertura ≥4 ángulos/lote. Es donde el
   `idea_score` se vuelve operativo.
3. **E5/E6 — Única-fuente de `gemini_examples.json` y solo ahí el sync + ejemplos
   loser→winner**: convierte el learning (Capa C) en algo que no se pierde entre
   2 workers. Riesgo alto (toca datos) pero es la única forma de que el teacher
   no siga enseñando a 2 archivos distintos.

**Primera espiga recomendada: E1** — Capa A offline como job read-only
(`/api/v2/ideas/criterio` + reporte por libro). Cero riesgo (no toca runtime ni
datos), costo ~1 día, y entrega la métrica (parrots, dispersión real por
elemento_central, %por-ángulo) que E2–E7 necesitan para A/B y para que la UI
muestre POR QUÉ una idea está mal antes de gastar cuota en enseñar.

---

## FASE 1 — ESTADO (implementado 2026-09-20)

**E1 ejecutado** — motor offline `idea_score` live + endpoint read-only + loope
de retroalimentación humana. Comportamiento real verificado contra el corpus
runtime (`uploads/gemini_examples.json`, parser exacto del worker) y los libros
del entorno (SE RUTEA EL MISMO gateway que FASE 0):

```
GET /api/v2/ideas/criterio?book_id=<bid>       200  (38473197881dc43c7f58c793b1b4564e 662-1)
GET /api/v2/ideas/parroting?book_id=<bid>      200
POST /api/v2/ideas/feedback                   201  upsert ON CONFLICT (book_id, idea_index)
D-G0-1 client_brief validator                   422  >1000 chars / control chars →
                                                 422?  NO: 202 si vacío/normal, 422 solo si inválido
v2_idea_score=False → 404                       404  (gate, retrocompat contrato previo)
```

- **Nombre/asunción clave del diseño**: el parroting en runtime usaba un literal
  e interno del worker (`_LOCALES_DEBILES` copia local). En F1 se centralizó en
  `core/use_cases/idea_score` como `_LOCALES_DEBILES` (frases completas:
  `"botánica narrativa"`, `"retrato entrañable"`, `"estampa editorial"`, …) y el
  worker ahora la importa desde ahí — **una sola fuente**, se acabó el desfase
  worker-vs-backend que causaba que una misma idea diera score distinto según
  qué proceso la mirara.
- **Parroting vs corpus**: reusa el parser EXACTO del runtime
  (`GeminiExamplesDB.generate_idea_corpus(genero)` → `_entry_to_few_shot_ref`),
  sin duplicar la lógica de parsing. Cada idea del libro real se compara contra
  las 10 refs curadas del corpus (fallback a corpus completo si el género no
  está en `generate_ideas:*`).
- **Resultados sobre datos reales** (book `4f9a0969-…`, 4 ideas): 2 ideas son
  parroting claro del ejemplo curado `Llave que Brota` (scores 0.98/0.96 con
  parroting_bloqueado=true), 2 son genéricas (creatividad flojea a 0.0 →
  score 0.175/0.15). El threshold 0.55 marca, no edita — READ-ONLY, cero
  mutación del libro.
- **Regla 7 (elemento central)**: ajustó el falso positivo — "una figura" /
  "el símbolo" sueltos → fallan (correcto), pero quedó documentado que nombres
  con sustantivo + adjetivo (p.ej. "una figura enmascarada") cumplen; el nombre
  genérico (`_LOCALES_DEBILES`) carga la penalización de creatividad en su
  lugar (0.2 − 0.3 → floor 0), no en cumplimiento.
- **D-G0-1**: `client_brief` normalizado en la frontera (strip; vacío→None;
  máx 1000 chars; sin caracteres de control → 422 claro). El contrato previo
  (`{}` → 202 force_regenerate=false) sigue intacto: mismo parque de tests F0
  (110→111) y E2E `{}` → 202.
- **QQ de la capa C**: feedback humano persiste en Postgres
  (`idea_feedback` PK compuesto, FK a books ON DELETE CASCADE), último
  like/dislike por (libro, idea_index) vía `ON CONFLICT` upsert — la capa de
  "enser señor-teacher" podrá leer conteos por idea sin re-DB.

**Pendientes documentados F1** (detrás de gate, no bloquean el cierre):
  - Los 2 libros crudos (`...50 words`, `ideal_output` roto) no son parte del
    corpus curado → parroting usa solo refs válidas (10 refs); el libro de
    8fb7fc9… (novela) falla parse por perfecto JSON roto (documentado).
  - `ángulo` solo afecta creatividad (no cumplimiento) — divergencia
    intencional vs doc original (el ángulo se evalúa en Capa B, no en
    cumplimiento de la idea).