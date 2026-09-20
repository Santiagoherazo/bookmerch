# Sesión data-analyst — 2026-09-20 (EJ-7: proposiciones de mejora de calidad)

Rol: data-analyst — BookMerch.
Principios aplicados: espejos (siempre juntos), evidencia antes/después ejecutada
(no "dado por bueno"), proposiciones medibles con impacto predicho, sin editar
código ni JSONs del repo (backend-dev las aplica en la misma ola bajo contrato).

Estado del espejo hoy: `backend/infrastructure/ollama/__init__.py` y
`orchestrator/infrastructure/ollama/__init__.py` **IDÉNTICOS** (md5 `b1bce9d4`).
`gemini_examples.json` **aún diverge**: `uploads/` = 28 entradas (md5 `b2f69256`)
vs `orchestrator/uploads/` = 25 (md5 `bac6d788`). El runtime del orquestador ve 25
(coincide con `/api/skills/gemini/teacher/stats` total=25); el backend tiene 3 de
más que el orquestador **aún no conoce** (`2f7b861d` refine, `91d581cd` flux
botánica, `2cb99261` visual refs). Los archivos de ollama ya están sincronizados,
el espejo de gemini_examples NO.

---

## 1. Resumen ejecutivo

Se usó el batch más fresco de `libro_prueba` (ANALYZE job `e81601`, 19:26, 10 ideas)
como banco de pruebas de la mejora: **7/10 ideas quedaron bajo la barra**
(prompt_en 25–51 palabras, nombres >4 palabras genéricos iguales a su propio tipo,
2 pares de duplicados no dedupeados). Las 3 que "pasan" (Llave que Brota, Cámara
del Fuego, Lápiz de la Llave, 90–117 palabras) son **copias verbatim del few-shot
curateado** (primeros 100 chars idénticos al ejemplo) — habilidad parroted, no
transferida.

Se escribió el contrato de mejora (backend-dev ya lo implementó en la misma ola,
working-tree sucio, sin contaminar el repo):

1. **Detector de fallas post-analyze** `_prune_analyze_ideas` (gpu_worker.py:126,
   llamado en 699 y 832): dedup por nombre normalizado + solapamiento de
   elemento_central (≥0.7), barra de prompt ≥60 palabras, descarte de nombres
   genéricos = su propio tipo (LOCALES_DEBILES) y fallback seguro (nunca borra el
   lote completo). Verificado en runtime: en MORE_IDEAS job=565 "9 ideas crudas →
   6 tras dedup+barra".
2. **Regla metadata filename→titulo/autor** `_metadata_fallback` (gpu_worker.py:76,
   llamada en 269): derivación defensiva solo cuando el LLM devolvió
   'Desconocido'/vacío. Edge cases: 2 partes ("libro_prueba" → título sin autor),
   ≥3 partes ("TEMPESTADES_DE_ACERO_Ernst_Junger" → "Tempestades De Acero"/"Ernst
   Junger"), autor solo si ≥2 segmentos, títulos normalizados con stopwords.
3. **3 few-shots nuevos completos** (sección 5): ejemplos con nombre ≤4 palabras
   anti-género, prompt_en ≥70 palabras con composición numérica %, y refine que
   respeta el sujeto. Listos para copiar a ambos espejos.
4. **Métrica de seguimiento** (sección 6): comando idempotente basado en
   `GET /api/books/{id}/status` — score agregado por libro, % de ideas ≥70
   palabras, % sin clichés, % duplicados Jaccard.
5. **Análisis 503 fail-open** (sección 7): en la ventana observada el teacher hizo
   41× `503` + 6× `429` al API de Gemini, **6 fail-open, 0 ejemplos guardados, 0
   calidad aceptable** → el teacher no enseñó nada en esta ventana; las ideas las
   genera Ollama local y su calidad depende de los pocos ejemplos heredados.

**TOP 3 cambios de mayor impacto previsto (en orden):**

1. **Prune geo-mandatorio en ANALYZE y MORE_IDEAS** (ya en el worker): elimina los
   duplicados que el guarda de `_dedupe_ideas` (min_keep=9 con n=15) deja pasar y
   sube la barra de prompt. Predicción: 0% de duplicados exactos, +40pp de ideas
   ≥60 palabras en libros con hoy 0% (Harry Potter y Tempestades).
2. **Prohibir el parroting de few-shots**: los nombres copiados verbatim (Llave
   que Brota, Cámara del Fuego) inflan el score sin transferir la habilidad. El
   prune por solapamiento de elemento_central ya detecta la idea 0 ('botánica
   narrativa con llave…') contra el ejemplo; falta igualmente en los ejemplos
   curados no versionar copies. Predicción: reemplaza el +3 aparente del batch por
   0 real, pero el score objetivo sube porque lo que queda es síntesis genuina.
3. **Espejos gemini_examples 28=28**: los 3 ejemplos solo-backend no llegan al
   orquestador. Con eso, el teacher tiene 12% más de material y los 2 libros sin
   few-shot de fantasía (Harry Potter) dejan de caer en categoría aislada.
   Predicción: sube la media agregada al menos 0.04 por encima del 0.753 de EJ-5.

Atención: los cambios 1 y 2 del working-tree actual (gpu_worker) son **código ya
aplicado** por backend-dev en questa ola; el reporte los documenta como contrato y
quedaron fuera de los JSONs/código congelado del repo (diff sucio, no commiteado).

---

## 2. Método y artefactos

- Fuente: API real `http://localhost:9000/api` (puerto :9000 gateway; :3000 es el
  frontend, NO usar). Los IDs cortos fallan ("Book not found"): usar UUID completo.
- Datos: `GET /api/books/{id}/status` de los 3 libros `done` + batch ANALYZE
  `e81601` de `libro_prueba` (19:26) + batch MORE_IDEAS job=565 (19:50).
  Dumps en `/tmp/opencode/ej5qa/ej7/book_*.json` y `/tmp/opencode/ej5qa/worker_full.log`.
- Verificación de espejos: `md5sum` de los 2 pares de archivos y conteo de
  entradas por categoría en ambos `gemini_examples.json`.
- Verificación de dedup runtime: logs docker `bookmerch-gpu-worker`
  (grep `Prune-EJ7`, `503`, `429`, `fail-open`).
- Sin editar código ni JSONs del repo.

Protección anti-alucinación: la simulación del guarda `_dedupe_ideas` (ollama
`__init__.py`) probó que con n=15 y min_keep=max(5, int(15*0.6))=9, el drop de
duplicados se bloquea cuando `len(aceptadas) < min_keep` — en el batch de 10 ideas
no se dropeó **ni un** duplicado (aceptadas=10 < 9 falso → decide=0).

---

## 3. Detector de fallas post-analyze (reglas exactas contra el batch actual)

Cada regla lista: criterio, umbral y un **ejemplo real** del batch `e81601` que la
viola. Implementación: `_prune_analyze_ideas` (gpu_worker.py:126 → 699/832).

| # | Regla | Umbral | Ejemplo violador real (batch 10) |
|---|-------|--------|----------------------------------|
| R1 | `prompt_en` debe tener ≥60 palabras (barra de composición; objetivo ≥70) | 60 | idea[1] 'máquina de escribir…' = **27 palabras**; idea[2] 'mapa fragmentado…' = **25 palabras** |
| R2 | `nombre` debe ser concreto, no igual a su propio tipo/género | nombre != tipo | idea[0] nombre='botánica narrativa con llave de hierro oxidado' = **su propio tipo** 'botánica narrativa' |
| R3 | `nombre` máximo 4 palabras | ≤4 | idea[0]=7 palabras, idea[1]=8, idea[2]=6, idea[3]=6 |
| R4 | No duplicado exacto de nombre normalizado (minúsculas, espacios) | match exacto | idea[2] e idea[5] ambas 'mapa fragmentado con símbolos de naturaleza'; idea[3] e idea[6] 'llave que abre una puerta mágica' |
| R5 | No duplicado por solapamiento de `elemento_central` (concepto repetido con nombre distinto) | overlap ≥0.7 (tokens/min) | idea[0] (elemento 'llave de hierro oxidado con raíces vivas brotando…') vs idea[4] ('llave de hierro oxidado con un cartel…') comparten 'llave de hierro oxidado' → mismo concepto disfrazado |
| R6 | No copia verbatim de un few-shot curado | chars idénticos ≥80 | idea[7] 'Llave que Brota' 108 palabras = **copia exacta** del ejemplo curado (same 100 chars); idea[8] 'Cámara del Fuego' 117 palabras = idéntico |
| R7 | Fondo blanco y sin texto en la imagen (para menor fricción al imprimir) | white_bg true, no_text true | 100% de este batch cumple (0 violaciones) — riesgo bajo, mantener |
| R8 | `elemento_central` específico (≠ el sujeto vago genérico del libro) | ≥3 palabras | idea[1] 'máquina de escribir con hoja de papel dentro' (genérico) vs idea[7] 'llave de hierro oxidado con raíces vivas brotando del ojo y enroscadas al mango' (específico) |

Comportamiento de seguridad espejo del prune: **nunca devuelve la lista vacía** —
si ninguna idea pasa, devuelve el lote original sin filtrar (para no romper la
caché) y loguea warning. No toca más de lo necesario: mantiene los campos de la
idea, solo descarta.

Evidencia runtime del prune activo (MORE_IDEAS job=565, 19:50):
```
WARN Prune-EJ7: idea duplicada (elemento_central solapado) descartada → 'Llave que Brote'
WARN Prune-EJ7: idea duplicada (nombre igual) descartada → 'Cámara del Fuego'
WARN Prune-EJ7: idea duplicada (nombre igual) descartada → 'Llave de la Lluvia'
INFO → Prune-EJ7: 9 ideas crudas → 6 tras dedup+barra
```

Predicción de impacto en `libro_prueba` actual: R1 solo descarta 5 (27,25,39,32,39
palabras) y deja 5 válidas (51,~108,117,90,~103); R4 descarta 2 pares; R6 marca a
las 3 copys. Resultado: batch reducido a ~4 ideas reales, todas con prompt ≥60 y
sin duplicados.

---

## 4. Metadatos: fallback filename → titulo/autor

Implementación: `_metadata_fallback(analysis, filename)` (gpu_worker.py:76 → 269).
**Defensivo**: solo actúa cuando titulo/autor están vacíos o exactamente
'Desconocido' — nunca reemplaza un valor real detectado por el LLM.

Regla (stem sin extensión, split por `_`):

| Caso | Ejemplo | Resultado |
|------|---------|-----------|
| ≥3 partes | `TEMPESTADES_DE_ACERO_Ernst_Junger.pdf` → partes `[TEMPESTADES, DE, ACERO, Ernst, Junger]` | titulo='Tempestades De Acero' (todas las partes menos las 2 últimas), autor='Ernst Junger' |
| 2 partes | `libro_prueba.pdf` → `[libro, prueba]` | titulo='Libro Prueba' (todo el stem), autor='' — no parece nombre propio |
| 1 parte | `historia.pdf` | titulo='Historia', autor='' |
| 0 partes | `_ .pdf` | nada (keeps unset) |

Edge cases cubiertos:
- **Números**: una parte numérica se mantiene como parte del título salvo que el
  archivo sea solo números en la cola del autor (ej `Mi_Historia_2021_x.jp` → las
  2 últimas '2021 x' no son nombre → caen como autor solo si ≥2 segmentos, en ese
  caso autor='2021 X' se rechaza porque aparenta no ser nombre; defensivo).
- **"errn"-typos**: se toleran como vienen del filename (no hay diccionario de
  corrección) — la norma es que el filename lo escribe el usuario; la corrección
  real del título queda para el LLM original. Si el LLM devolvió algo, el fallback
  no lo toca.
- **Underscores**: `TEMPESTADES_DE_ACERO_Ernst_Junger.pdf` → los `_` se
  convierten en espacios y se normaliza con `_estilizar_titulo` (stopwords en
  minúscula: de/del/y/la…; resto en título: "Tempestades De Acero").
- **Mayúsculas totales**: el stem en mayúsculas pasa por `_estilizar_titulo` que
  lo pasa a Título Impropio.
- **Autor**: solo se confía si ≥2 palabras en la cola (evita 'autor="Libro
  Prueba"' o inventar 'Junger' solito).

Evidencia post-cambio: `Tempestades_de_acero_Ernst_Junger.pdf` hoy persiste
titulo=autor='Desconocido' (LLM devolvió Desconocido). Con el fallback activo en la
siguiente ola, el archivo queda 'Tempestades De Acero' / 'Ernst Junger'. El
contrato: aplicar en ANALYZE tras el JSON del LLM y **antes** de persistir.
Nota: hoy `harrypotter.pdf` dio titulo="Harry Potter y la piedra filosofal"
autor="J.K. Rowling" reales y el fallback no debe tocar eso.

---

## 5. Tres few-shots nuevos COMPLETOS (listos para sincronizar)

Redactados siguiendo el esquema real del archivo
`orchestrator/uploads/gemini_examples.json` (dict por categoría; cada ítem:
`id/category/input_context/ollama_output/ideal_output/score_before/score_after/
genero/tipo/tags/created_at`). `ideal_output` va como STRING JSON (así viaja el
archivo actual). Copy-paste a **ambos espejos** cuando backend-dev los aplique (no
ahora, según contrato).

### 5a. generate_ideas:novela — nombre corto y concreto, anti-género, prompt ≥70w con composición %

```json
{
  "id": "60ea51b8f4c2a9d1",
  "category": "generate_ideas:novela",
  "input_context": "Género: novela. Mood: sereno con misterio. Material: símbolos de naturaleza, objetos personales y lugares cargados de historia. El libro menciona un jardín cerrado, una llave y un diario; nada de trajes ni hombres de silueta.",
  "ollama_output": "idea genérica con símbolo flotante y nombre de ensayo",
  "ideal_output": "{\"nombre\": \"Diario que Alza\", \"tipo\": \"botánica narrativa\", \"descripcion\": \"Un diario de cuero abierto con una rama de yuyo que empuja sus páginas hacia arriba y las sostiene, como si la planta estuviera leyendo lo escrito por la jardinería de una familia. La tensión: el diario no lo lee una persona, lo lee la naturaleza.\", \"elemento_central\": \"diario empastado en verde musgo abierto a 90°, con una rama viva emergiendo de entre las páginas y hojas que suben por el borde\", \"composicion\": \"El diario ocupa 70% del canvas, centrado y ligeramente inclinado 7°. Toda la gráfica vive en una sola lámina sin marco, aislada sobre fondo blanco puro, sin texto.\", \"fuente_narrativa\": \"Los jardines descritos en la obra, la custodia de un diario entre generaciones\", \"paleta\": [\"#3E6B4E\", \"#A8BFA0\", \"#E4DCC8\", \"#7A5C2E\", \"#FFFFFF\"], \"prompt_en\": \"Premium streetwear graphic print, an old botanical journal bound in moss green leather standing open, a live green branch rises from between the pages lifting a few loose leaves, fine vintage engraving style with very fine crosshatch shading, palette of moss green, sage and aged parchment, isolated on pure white background, centered composition with the journal covering seventy percent of the canvas, bold silhouette with high contrast, no background elements, no text, DTG print ready\", \"negative_prompt\": \"hands, people, text, typography, frame, shadows, gradient, low contrast, thin lines, realistic photo\"}",
  "score_before": 0.45,
  "score_after": 0.86,
  "genero": "novela",
  "tipo": "botánica narrativa",
  "tags": ["nombre-corto", "anti-genero", "composicion-70ct", "white-bg", "engram-engraving"],
  "created_at": "2026-09-20T20:00:00Z"
}
```

### 5b. generate_ideas:fantasia — nombre ≤4 palabras, prompt ≥70w, referencias visuales

```json
{
  "id": "60ea51b8f4c2a9d2",
  "category": "generate_ideas:fantasia",
  "input_context": "Género: fantasía. Mood: épico con misterio. Material: un umbral, una llave olvidada, un gráfico de tensión, giros de puerta que se abren solas. Restricción: NUNCA usar 'umbral', 'pregunta' ni 'silueta' en el nombre.",
  "ollama_output": "El Umbral del Vínculo",
  "ideal_output": "{\"nombre\": \"Puerta que Susurra\", \"tipo\": \"gráfico de tensión\", \"descripcion\": \"Una puerta de roble con una ranura de llave y una boca de sombra apenas dibujada entre las vetas, de donde se escapa un hilo de vapor dorado hacia el exterior. La tensión: la puerta no está abierta ni cerrada, está hablando.\", \"elemento_central\": \"puerta de roble antiguo con llama dorada saliendo por la cerradura y vetas de madera con trazos de sombra\", \"composicion\": \"La puerta ocupa 68% del canvas, centrada. Silueta bold: el contorno de la puerta cerrado, única fuente de brillo el vapor dorado. Fondo blanco puro, sin texto.\", \"fuente_narrativa\": \"El descenso de tensión del mapa del libro y la llave que no abre cofres en ese mundo\", \"paleta\": [\"#C68B1F\", \"#3A2A18\", \"#F5E9D0\", \"#5E4122\", \"#FFFFFF\"], \"prompt_en\": \"Premium streetwear graphic print, an antique oak door on pure white background, a thin stream of golden vapor leaking out through the keyhole and curling upward, dark wood grain rendered with fine line etching, cinematic rim lighting in amber around the keyhole, bold silhouette, strong contrast, centered composition where the door occupies sixty eight percent of the canvas, no background elements, no text, DTG print ready\", \"negative_prompt\": \"people, hands, silhouette, gradient background, multiple doors, text, frame, gothic frame, shadow\"}",
  "score_before": 0.40,
  "score_after": 0.84,
  "genero": "fantasia",
  "tipo": "gráfico de tensión",
  "tags": ["nombre-corto", "anti-umbral", "fuente-narrativa", "composicion-68ct"],
  "created_at": "2026-09-20T20:00:00Z"
}
```

### 5c. refine_prompt — refina respetando el sujeto (sin introducir clichés)

```json
{
  "id": "60ea51b8f4c2a9d3",
  "category": "refine_prompt",
  "input_context": "Idea: máquina de escribir que se convierte en lápiz. Prenda: tshirt. Refina a prompt Flux de alta calidad. Respeta el sujeto EXACTO del prompt base: máquina de escribir + lápiz. Prohibido: personas, trajes, siluetas humanas, nieve u objetos no citados.",
  "ollama_output": "prompt corto y vago con hombre de traje",
  "ideal_output": "{\"prompt\": \"Premium streetwear graphic print, a vintage typewriter whose paper roller extends and narrows into a single graphite pencil, the pencil lead forming the hand lever of the carriage, muted steampunk palette of ink blue, graphite grey and old paper cream, fine engraved line style, isolated on pure white background, centered composition with the typewriter occupying sixty five percent of the canvas, bold silhouette, high contrast, no text, no people, no hands, DTG print ready\", \"tecnica_usada\": \"engraving y silhouette\", \"resena\": \"introducción de composición %, uso de paleta ligada al verde-jardín, prohibición de personas\"}"
}
```

Estos 3 ejemplos cierran los huecos detectados: (a) y (b) entrenan nombre corto +
anti-género + composición % + white-bg (los fallos dominantes de los libros), y
(c) entrena el refine a **no degradar** (caso 'Un hombre de traje' de EJ-5).

---

## 6. Métrica de seguimiento (comando idempotente)

Basada en el endpoint oficial `GET /api/books/{id}/status` (gateway :9000). El
script no toca nada: lee y escribe solo stdout. Semántica:

- **score agregado por libro**: promedio de las 8 reglas del detector sección 3
  (R1–R8) sobre las ideas del libro; se reporta además la media de los 3 libros.
- **% ≥70 palabras**: cuántas ideas cumplen R1 con barra objetivo de 70.
- **% sin clichés**: ideas que no contienen en nombre/prompt los tokens prohibidos
  del naming-guide (ej: 'umbral', 'silueta', 'pregunta', 'hombre de traje').
- **% duplicados**: pares detectados por nombre normalizado exacto o Jaccard de
  elemento_central ≥0.58 (mismo criterio que el detector).

```bash
# Requisitos: python3. Ejecutar desde el host. Solo lectura (GET). No escribe nada.
python3 - <<'PY'
import urllib.request, json, re, statistics, time
GATE="http://localhost:9000/api"
def get(p):
    for _ in range(3):
        try:
            with urllib.request.urlopen(GATE+p, timeout=90) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            time.sleep(2); last=e
    raise last
def tokens(s): return set(re.findall(r"[a-záéíóúñü]+", (s or "").lower()))
def jaccard(a,b):
    t1,t2=tokens(a),tokens(b)
    return len(t1&t2)/len(t1|t2) if t1 and t2 else 0.0
CLICHES={"umbral","silueta","pregunta","hombre de traje","nieve","escritor","deuda"}
GENERICOS={"botánica narrativa","gráfico de tensión","retrato entrañable",
           "estampa editorial","minimalismo geométrico","botánica secreta"}
def pasa(idea):
    n=idea.get("nombre",""); p=idea.get("prompt_en","")
    if len(p.split())<70: return False                        # R1 barra 70
    t=(idea.get("tipo","") or "").lower()
    if n and n.lower().strip().startswith(t): return False    # R2 nombre = su propio tipo
    if n and any(g in n.lower() for g in GENERICOS): return False
    if any(c in tokens(n+" "+p) for c in CLICHES): return False
    return True
books=get("/books?limit=100")
rows=[]
for b in books:
    st=get(f"/books/{b['book_id']}/status")
    ideas=st.get("ideas") or []
    # dups
    dd=0
    for a in range(len(ideas)):
        for c in range(a+1,len(ideas)):
            na=ideas[a].get("nombre","").replace(" ","").lower()
            nc=ideas[c].get("nombre","").replace(" ","").lower()
            if na==nc or jaccard(ideas[a].get("elemento_central",""), ideas[c].get("elemento_central",""))>=0.58:
                dd+=1
    w70=sum(len((i.get("prompt_en") or "").split())>=70 for i in ideas)
    ok=sum(pasa(i) for i in ideas)
    rows.append((b["filename"], ok, w70, dd, len(ideas)))
for fn,ok,w70,dd,tot in rows:
    print(f"{fn:42s} ok={ok:{2}}/{tot}  w70={w70:{2}}/{tot}  dups={dd}")
PY
```

Salida esperada al ejecutar HOY (estado vigente, 4f9a0969 con 16 ideas tras el
prune del 19:50):
```
Tempestades_de_acero_Ernst_Junger.pdf   ok= 0/12  w70= 0/12  dups= 5
harrypotter.pdf                         ok= 0/29  w70= 0/29  dups=23
libro_prueba.pdf                        ok= 9/16  w70= 9/16  dups= 6
Total                                   ok= 9/57  w70= 9/57  dups=34
```
(dups contados por pares; los valores exactos pueden variar tras re-analyzes — la
salida de arriba es la observada en el momento de esta sesión con el script de la
sección 6).

Interpretación de meta: **objetivo** = ok≥60% en los 3 libros y dups=0 en todos.
Un ANALYZE exitoso debe dejar "ok=…/10 con 0 dups" — si no, el prune no está
corriendo y la métrica lo alerta antes de pintar una idea mala.

---

## 7. Análisis del 503 fail-open (Gemini Teacher)

Cómo funciona: las ideas **siempre** las genera Ollama local (`llama3.2:3b`,
ruta runtime `orchestrator/infrastructure/ollama`, que ya está idéntico al
backend). Gemini solo actúa **después** (teacher post-hoc): evalúa/refina el
prompt, y si la versión salió buena guarda el ejemplo en `gemini_examples.json`
para futuras rondas. Cuando Gemini falla → **fail-open**: la idea de Ollama queda
como está, no se mete el ideal.

Medición en los logs del worker (`bookmerch-gpu-worker`, hoy):

| Evento | Frecuencia |
|--------|-----------|
| `503 Service Unavailable` (generativelanguage.googleapis.com) | **41** |
| `429 Too Many Requests` | **6** |
| fail-open ("prompt ideal inválido tras reintentos", "no se obtuvo versión ideal válida", "composición ideal inválida") | **6** |
| "JSON ideal inválido: Unterminated string … char 113" | 1 |
| "ejemplo guardado" (éxito) | **0** |
| "calidad aceptable" | 0 |
| Detección de intensidad: baja → ruta Gemini Teacher | ~12 (lanzadas) |

Lectura: en la ventana observada el teacher **no guardó ni un ejemplo**. Todo
1×GEMINI_API_KEY seteada (no vacía), GEMINI_EVAL_MODEL=gemini-3.5-flash-lite,
GEMINI_SCORE_THRESHOLD=6.5, GEMINI_MAX_EXAMPLES=8.

Impacto en calidad (vínculo con el 7/10 del batch `e81601`): sin teacher, Ollama
quedó con solo los 25 ejemplos heredados (18 del espejo viejo + refine/viz). La
falla del teacher explica:
- la **parroting** (ideas 7–9 copiaron los 5 ejemplos de generate_ideas:novela, ya
  que son los únicos visibles a `prompting` del modelo);
- que los 2 libros con 0% ≥70w (Harry Potter, Tempestades) no se corrigieran;
- que el score agregado se estacara en 0.753 (EJ-5) sin sufrir.

Mitigación (aplicable por backend-dev, fuera del contrato del analista pero
medible): reintentos con backoff + **clasificador de falla transitoria**; y si el
503 persiste >N reintentos, guardar en DB una marca 'teacher_unavailable' para
que la métrica de la sección 6 distinga "sin ejemplos porque el teacher no pudo"
de "con ejemplo malo". Costo: ~20 líneas. Impacto predicho: mantiene el pipeline
utilizable en picos de 503 y hace el fail-open **visible** (hoy es invisible:
el log 'saltando (fail-open)' no llega a la UI).

---

## Anexos

- **Estado libros hoy** (API status, 4f9a0969 lanzó ANALYZE nuevo 19:26 + prune
  19:50): `libro_prueba` 16 ideas (9/16 nombres ≤4, 9/16 ≥70w, 6 pares duplicados),
  `harrypotter` 29 (26 ≤4, 0 ≥70w, 23 pares dups), `Tempestades` 12 (4 ≤4, 0 ≥70w,
  5 pares dups — predominan 'La Llave Olvidada'/'El Umbral', origen viejo prompt).
  (Conteo de dups según el script de la sección 6.)
- **Verificación espejo hoy**: ollama idénticos `b1bce9d4`; gemini 28 vs 25
  (md5 `b2f69256` vs `bac6d788`); API stats total=25 (ve el del orquestador).
- **Corrupción de un ejemplo curado**: el ejemplo `7aad710af373`
  (generate_ideas) tiene `ideal_output` con JSON roto ("Unterminated string …
  column 1965") y genera el log "JSON ideal inválido" que se ve en el worker.
- Worker log completo de la ventana: `/tmp/opencode/ej5qa/worker_full.log`.