"""
Adaptador Ollama — implementa LlmPort.
Toda la lógica de prompts y parseo JSON vive aquí.

v45 — Mejoras de creatividad y composición de merch:
  - _build_idea_prompt: mentalidad de art director streetwear, no "ilustrador del libro".
    Restricciones paradójicas que fuerzan originalidad en modelos pequeños.
    Tipos de idea libres (el modelo inventa la categoría en lugar de elegir de lista).
    prompt_en estructurado con jerarquía: elemento principal + secundario + tipografía/textura.
    Campo "composicion" para describir la distribución espacial de los elementos.
    Temperatura subida a 0.97 para máxima variedad (el validator reintenta si falla JSON).
  - refine_prompt: reescrito para generar composiciones de merch profesional.
    Estructura en 5 pasos: elemento principal → secundario → relación espacial → técnica → specs.
    Mínimo 70 palabras en el prompt final para dar contexto suficiente a Flux.
    Integración de tipografía como parte del arte, no como caption decorativo.

v19: Logger dedicado BookMerchLogger("ollama") con archivo /logs/bookmerch_ollama.log
     y publicación en Redis → el frontend puede leer el estado en tiempo real.
"""

from __future__ import annotations
import json, re, os, sys, datetime, math, base64
from collections import Counter
from typing import Callable, Optional
import httpx

from core.domain.entities import BookAnalysis, DesignIdea, OllamaConfig
from core.domain.complements import ComplementPlan
from core.ports import LlmPort, LlmConfigPort
from infrastructure.validation import LlmResponseValidator

# ── Dedup determinista post-hallazgo ────────────────────────────────────────
# El LLM 3b tiende a reciclar el mismo concepto con nombres parecidos dentro y
# entre lotes. Confiar solo en "EVITA repetir" (exclude_note) es frágil, así que
# filtramos aquí en Python: mismo nombre o elemento_central casi idéntico = drop.
_DEDUP_NOMBRE_EXACTAS   = True
_DEDUP_OVERLAP_MIN      = 0.58   # overlap (jaccard/containment) del elemento_central
_DEDUP_KEEP_RATIO       = 0.60   # nunca devolvemos menos de n*0.6 elementos


def _txt_tokens(s: str) -> set[str]:
    """Tokens alfanuméricos en minúsculas — materia prima del dedup."""
    if not s:
        return set()
    return set(re.findall(r"[a-záéíóúüñ0-9]{3,}", s.lower().replace("-", " ")))


def _central_overlap(a: str, b: str) -> float:
    """1.0 si idénticos, fracción si uno contiene al otro, jaccard si mezclado."""
    ta, tb = _txt_tokens(a), _txt_tokens(b)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    inter = len(ta & tb)
    cont  = max(inter / min(len(ta), len(tb)), inter / max(len(ta), len(tb)))
    jac   = inter / len(ta | tb)
    return max(cont, jac)


def _dedupe_ideas(items: list[dict], n: int) -> list[dict]:
    """Dropea dups de nombre y de elemento_central; mantiene al menos n*0.6."""
    if not items:
        return items
    accepted: list[dict] = []
    min_keep = max(5, int(n * _DEDUP_KEEP_RATIO))
    for it in items:
        if not isinstance(it, dict):
            continue
        nombre = str(it.get("nombre", "")).strip().lower()
        centro = str(it.get("elemento_central", "")).strip()
        repeated = False
        for ok in accepted:
            if _DEDUP_NOMBRE_EXACTAS and nombre and nombre == str(ok.get("nombre", "")).strip().lower():
                repeated = True
                break
            if centro and len(_txt_tokens(centro)) >= 3 and _central_overlap(centro, str(ok.get("elemento_central", ""))) >= _DEDUP_OVERLAP_MIN:
                repeated = True
                break
        if repeated and len(accepted) >= min_keep:
            continue
        accepted.append(it)
    return accepted


# ── FASE 2 proposer v2 (brain-v2 §3.1c/§3.2) ────────────────────────────────
# El ángulo deja de ser un campo opcional del LLM: cada slot del lote se rota
# a una etiqueta canónica, la consigna de ángulo se inyecta en el prompt y un
# best-of-K con diversidad valida/re-muestrea (fallback SIN_ANGULO, sin fallar).
from core.use_cases.proposer_v2 import (
    ANGULOS_BRAIN_V2,
    BEST_OF_K_ATTEMPTS,
    MAX_SLOT_RETRIES,
    SIN_ANGULO,
    canonical_angulo,
    parse_candidate,
    refine_slot,
    rotacion_angulos,
)

_ANGLE_CONSIGNS = {
    "OBJETO_COTIDIANO→EMBLEMA": "Eleva un objeto cotidiano del libro a ícono ceremonial (escala, luz, aislamiento). No es adorno: es el objeto como pieza de culto.",
    "ANACRONISMO":             "Muestra el objeto en una época/técnica que no le corresponde (grabado sXVII, lámina médica, cartografía) — el anacronismo es el giro.",
    "METAFORA_MATERIAL":       "El significado se expresa por la MATERIA del objeto (óxido, costura, tinta, desgaste), no por una escena.",
    "CONTRASTE_ESCALA":        "Cambia la escala del objeto (micro o macro) contra algo de escala conocida — la escala es el punto.",
    "SUBVERSION_CLICHE":       "Invierte el cliché del género: la llave que NO abre, el umbral que no se cruza, la pregunta sin respuesta.",
    "FIGURA_OCULTA":           "Un rostro/figura emerge del patrón, la textura o el interior del objeto — se ve de lejos como patrón, de cerca como figura.",
    "BIFURCACION_TEMPORAL":    "Cruza dos momentos del libro en una sola imagen (díptico antes/después, el mismo objeto en dos estados).",
    "MICRO_EXTRAÑO":           "El detalle microscópico/extraño del objeto es el protagonista; recompensa mirar de cerca.",
}

SOLO_ESTE_LIBRO = (
    "\n━━━ TEST 'SOLO ESTE LIBRO' (aplica a CADA idea, no lo saltes) ━━━\n"
    "1) ¿El nombre depende de un objeto/frase/personaje ESPECÍFICO de este libro?\n"
    "   Si cambiás de género y el nombre sigue funcionando → es genérico, descártala.\n"
    "2) ¿El elemento_central cruza 2+ elementos que SOLO coexisten en este libro\n"
    "   (personaje×objeto, escenario×frase, objeto×momento)? Una sola referencia no basta.\n"
    "3) PROHIBIDO usar como contenido del diseño personas, historias, objetos o universos\n"
    "   ajenos a este libro (artistas reales, otras obras, pop culture, memes).\n"
    "   Todo lo que se dibuje sale EXCLUSIVAMENTE de la MATERIA PRIMA de abajo.\n"
)


def _materia_prima_resumen(d: dict) -> str:
    """Lista compacta de nombres de materia prima (máx ~1200 chars, no duplica el JSON)."""
    def _names(key: str, maxn: int) -> str:
        vals = d.get(key) or []
        out = []
        for v in vals[:maxn]:
            if isinstance(v, dict):
                out.append(str(v.get("nombre") or v.get("name") or (list(v.values())[0] if v else "")))
            else:
                out.append(str(v))
        return ", ".join(x for x in out if x) or "—"

    return (
        "\nMATERIA PRIMA DISPONIBLE DE ESTE LIBRO (ÚNICA fuente permitida):\n"
        f"  • Personajes: {_names('personajes', 8)}\n"
        f"  • Escenarios: {_names('escenarios', 6)}\n"
        f"  • Situaciones: {_names('situaciones', 8)}\n"
        f"  • Frases icónicas: {_names('frases_iconicas', 8)}\n"
        f"  • Símbolos/objetos: {_names('simbolos', 8)}\n"
        f"  • Citas: {_names('citas', 6)}\n"
    )[:1200]


def _angle_directives_section(angles: list[str]) -> str:
    """Sección de consignas de ángulo (rotación por slot) para el prompt."""
    if not angles:
        return ""
    codes = ", ".join(ANGULOS_BRAIN_V2)
    lines = [
        "\n━━━ ÁNGULO OBLIGATORIO (uno distinto por idea; decláralo en 'angulo') ━━━",
        "CÓDIGOS VÁLIDOS — el campo 'angulo' SOLO acepta texto literal de uno de estos 8 códigos: "
        f"«{codes}». NO traduzcas, NO parafrasees, NO inventes otro nombre: elige y escribe el código exacto.",
    ]
    for idx, a in enumerate(angles):
        consigna = _ANGLE_CONSIGNS.get(a, "")
        lines.append(f"[ÁNGULO #{idx+1}]: {a}" + (f" — {consigna}" if consigna else ""))
    return "\n".join(lines) + "\n"


def _build_parroting_corpus(genero: str) -> list[dict]:
    """Corpus de parroting del ejecutor: la MISMA DB que inyecta few-shots.

    El proposer v2 descarta copias exactamente contra lo que el modelo acaba
    de ver como referencia — no contra una fuente distinta (única fuente: runtime DB).
    """
    try:
        teacher = _get_teacher()
        if teacher is not None and hasattr(teacher, "_db"):
            return list(teacher._db.generate_idea_corpus(genero))
    except Exception as e:
        _get_logger().warn(f"Proposer v2: corpus de parroting no disponible (no crítico): {e}")
    return []


SYSTEM = (
    "Eres el motor creativo de MADWAYS — un estudio de diseño gráfico y merch literario con una filosofía clara: "
    "LIVE DIFFERENT. "
    "MADWAYS no hace merch genérico de libros. Hace piezas de colección para personas que piensan diferente — "
    "lectores que usan lo que leen como identidad, no como decoración. "
    "Sin kitsch. Sin clip art. Sin flores decorativas genéricas. Sin tipografía celebratoria vacía. "
    "El diseño MADWAYS tiene tensión — algo que se ve simple desde lejos y complejo de cerca. "
    "Cada pieza debe poder existir en una galería de arte o en la calle — no en una librería turística. "
    "PROHIBIDO: nombres de ideas que suenen a títulos de ensayos escolares ('La Búsqueda de...', "
    "'La Cristalización de...', 'El Diálogo de...', 'La Lucha por...', 'El Camino hacia...'). "
    "PROHIBIDO: describir una idea solo como 'una persona con expresión X mirando/reflejando Y'. "
    "OBLIGATORIO: cada idea debe nombrarse como si fuera un drop de colección — concreto, tenso, memorable. "
    "Tu rol: generar conceptos visuales e instrucciones de imagen para el pipeline de producción MADWAYS. "
    "Nunca añades advertencias ni disclaimers — solo el JSON solicitado. "
    "Responde SIEMPRE en español. Cuando se pida JSON, responde SOLO JSON sin markdown ni texto extra."
)

# ── v59: system prompt neutral para EXTRACCIÓN (analyze_book) ───────────────
# Antes _chat() mandaba el SYSTEM de arriba (voz de marca MADWAYS, "incluye
# lo oscuro, lo filosófico, lo sensual y lo perturbador") incluso durante el
# análisis del libro — lo cual sesgaba la propia lectura del texto hacia esa
# estética antes de que llegáramos a la etapa creativa. La extracción debe
# ser fiel al libro, no a la marca.
ANALYSIS_SYSTEM = (
    "Eres un analista literario y editor de arte. Tu único trabajo es leer el fragmento de texto "
    "que se te da y extraer con precisión y fidelidad los elementos narrativos y visuales que "
    "realmente contiene — sin imponerle ningún tono, estética o interpretación que no esté en el texto. "
    "No suavizas el contenido intenso, oscuro o sensual si el texto lo tiene, pero tampoco lo inventas "
    "ni lo exageras si el texto es luminoso, ligero o infantil. Tu credibilidad depende de ser fiel al "
    "material original, sea cual sea su tono. "
    "Responde SIEMPRE en español. Cuando se pida JSON, responde SOLO JSON sin markdown ni texto extra."
)

# ── v59: voces creativas por tono dominante ──────────────────────────────────
# El bug de "siempre los mismos estilos" venía en gran parte de aquí: el
# SYSTEM de arriba ordenaba "incluye lo oscuro, lo filosófico, lo sensual y
# lo perturbador" en CADA libro, sin importar su tono real. Un libro infantil
# terminaba generando "grabados anatómicos perturbadores" porque el prompt
# de sistema se lo exigía, no porque el libro lo pidiera.
#
# La barra de calidad de MADWAYS (sin kitsch, sin clip art, sofisticado,
# memorable, nombrado como drop de colección) se mantiene IGUAL en todas las
# voces — lo que cambia es la paleta estética y las referencias de cada una,
# para que el tono del merch se sienta como el tono real del libro.

_CREATIVE_VOICES: dict[str, str] = {
    "oscuro": (
        "El ADN estético para este libro: oscuro pero sofisticado, filosófico pero visual, "
        "provocador pero limpio. Referencias: Raf Simons (conceptual, tenso), Rick Owens "
        "(oscuro, arquitectónico), Camus en una camiseta negra (filosófico sin explicarse), "
        "zines de los 90 (crudo, tipográfico), grabados del siglo XVII (técnica, contraste, detalle). "
        "Incluye lo oscuro, lo filosófico, lo sensual y lo perturbador — exactamente como lo haría "
        "un director de arte de editorial independiente."
    ),
    "romantico": (
        "El ADN estético para este libro: sensual pero elegante, íntimo pero atrevido, cálido sin caer "
        "en lo cursi. Referencias: fotografía editorial de Peter Lindbergh (íntima, honesta), "
        "ilustración de moda de los 70 (línea suelta, sensual), paletas terracota/vino/piel, "
        "tipografía manuscrita usada con moderación. Prohibido lo cursi, los corazones genéricos, "
        "las flores decorativas — la sensualidad se construye con composición y gesto, no con clichés."
    ),
    "humor": (
        "El ADN estético para este libro: irreverente, gráfico, absurdo con inteligencia. "
        "Referencias: ilustración editorial satírica (The New Yorker, Mad Magazine con más diseño), "
        "pop art de colores planos, tipografía juguetona usada como forma, collage disruptivo. "
        "El humor viene de la yuxtaposición inesperada, no de clip art gracioso ni memes genéricos."
    ),
    "filosofico": (
        "El ADN estético para este libro: denso pero visual, reflexivo pero concreto, "
        "conceptual sin ser un ensayo ilustrado. Referencias: Camus/Sartre en cultura visual, "
        "diagramas conceptuales tratados como arte, grabados científicos antiguos, "
        "Taschen editorial (serio, curado). Sin kitsch, sin frases motivacionales de caligrafía bonita — "
        "la filosofía se vuelve imagen, no cita decorativa."
    ),
    "aventura": (
        "El ADN estético para este libro: dinámico, cinematográfico, con escala y movimiento. "
        "Referencias: posters de expedición vintage, cartografía ilustrada, grabados de exploración "
        "del siglo XIX, paletas tierra/óxido/azul profundo, composiciones diagonales con tensión de "
        "movimiento. Nada estático — cada pieza sugiere que algo está a punto de pasar."
    ),
    "melancolico": (
        "El ADN estético para este libro: nostálgico, contemplativo, bello en su tristeza. "
        "Referencias: fotografía analógica desgastada, acuarela diluida, paletas grisáceas/sepia/azul "
        "desvaído, composiciones con mucho espacio negativo que respiran soledad. "
        "La melancolía se construye con lo que falta en la imagen, no con lágrimas literales."
    ),
    "luminoso": (
        "El ADN estético para este libro: cálido, esperanzador, honesto sin ser infantil ni cursi. "
        "Referencias: ilustración editorial contemporánea (tipo Chris Ware pero cálido), acuarela y "
        "gouache con paletas vivas, botánica ilustrada, collage de papel recortado, líneas limpias "
        "y juguetonas. Sin flores genéricas de clip art, sin frases motivacionales de Pinterest — "
        "la calidez se construye con color y composición sofisticados, no con dulzura barata."
    ),
    "neutral": (
        "El ADN estético para este libro: limpio, editorial, conceptual sin dramatismo forzado. "
        "Referencias: diseño editorial suizo (grid, tipografía precisa), diagramas técnicos tratados "
        "como arte, fotografía documental, paletas neutras con un solo acento de color. "
        "La sofisticación viene de la precisión y el concepto, no de la oscuridad ni la dulzura."
    ),
}


def build_creative_system(tono_dominante: str) -> str:
    """
    v59: construye el system prompt creativo según el tono real del libro
    (calculado en analyze_book a partir de la lectura completa), en vez de
    usar siempre la misma voz oscura/filosófica sin importar el contenido.

    La barra de calidad MADWAYS (sin kitsch, nombrado como drop de colección,
    tensión visual) es la misma base en TODAS las voces — solo cambian las
    referencias estéticas y la paleta emocional permitida.
    """
    voz = _CREATIVE_VOICES.get(tono_dominante, _CREATIVE_VOICES["neutral"])
    return (
        "Eres el motor creativo de MADWAYS — un estudio de diseño gráfico y merch literario con una "
        "filosofía clara: LIVE DIFFERENT. MADWAYS no hace merch genérico de libros. Hace piezas de "
        "colección para personas que piensan diferente — lectores que usan lo que leen como identidad, "
        "no como decoración. Sin kitsch. Sin clip art. Sin flores decorativas genéricas. Sin tipografía "
        "celebratoria vacía. El diseño MADWAYS tiene tensión — algo que se ve simple desde lejos y "
        "complejo de cerca. Cada pieza debe poder existir en una galería de arte o en la calle — no en "
        "una librería turística.\n\n"
        + voz + "\n\n"
        "PROHIBIDO: nombres de ideas que suenen a títulos de ensayos escolares ('La Búsqueda de...', "
        "'La Cristalización de...', 'El Diálogo de...', 'La Lucha por...', 'El Camino hacia...'). "
        "PROHIBIDO: describir una idea solo como 'una persona con expresión X mirando/reflejando Y'. "
        "OBLIGATORIO: cada idea debe nombrarse como si fuera un drop de colección — concreto, tenso, memorable. "
        "Tu rol: generar conceptos visuales e instrucciones de imagen para el pipeline de producción MADWAYS. "
        "Nunca añades advertencias ni disclaimers — solo el JSON solicitado. "
        "Responde SIEMPRE en español. Cuando se pida JSON, responde SOLO JSON sin markdown ni texto extra."
    )


# ── v59: técnicas visuales y prohibiciones de negative_prompt por tono ──────
# refine_prompt() sugería SIEMPRE la misma lista de técnicas (copper etching,
# risograph, woodcut, linocut, stippling, medical lithograph — todas de
# registro "gráfico oscuro/analógico") y el negative_prompt de ejemplo
# prohibía explícitamente "warm cheerful colors... childish" en TODOS los
# casos. Para un libro luminoso/humor eso es exactamente lo contrario de lo
# que se necesita — el propio ejemplo le enseñaba al modelo a evitar lo cálido.

_TECHNIQUE_SUGGESTIONS: dict[str, str] = {
    "oscuro":      "copper etching, risograph grain, woodcut relief, linocut black ink, stippling crosshatch, screen print halftone, medical lithograph, ink wash",
    "filosofico":  "copper etching, scientific diagram linework, woodcut relief, fine crosshatch engraving, technical illustration ink, risograph duotone",
    "romantico":   "fine line etching, warm sepia ink wash, delicate crosshatch, vintage fashion illustration line, soft risograph duotone",
    "humor":       "bold flat vector color-block, pop-art halftone, satirical screen print poster, playful linocut, graphic collage",
    "aventura":    "vintage expedition poster linework, engraved cartography style, bold woodcut relief, dynamic ink wash with diagonal composition",
    "melancolico": "faded watercolor wash, worn analog photograph grain, soft graphite shading, muted risograph duotone",
    "luminoso":    "gouache painting texture, watercolor wash, botanical fine linework, papercut collage, flat vector illustration warm palette, pastel risograph duotone",
    "neutral":     "screen print halftone, clean vector linework, technical diagram ink, risograph duotone",
}

# Prohibiciones que SOLO aplican quitar cuando el tono es cálido — en el
# resto de tonos se mantienen (no tiene sentido un thriller "childish").
_WARM_BAN_TONES = {"luminoso", "humor", "aventura"}


def _technique_suggestions_for(tono_dominante: str) -> str:
    return _TECHNIQUE_SUGGESTIONS.get(tono_dominante, _TECHNIQUE_SUGGESTIONS["neutral"])


def _negative_prompt_warm_ban(tono_dominante: str) -> str:
    """Fragmento de negative_prompt que banea lo cálido/infantil — solo se
    incluye si el tono del libro NO es cálido/humorístico/aventura."""
    if tono_dominante in _WARM_BAN_TONES:
        return ""
    return "warm cheerful colors, celebration aesthetic, low detail, simple shapes, cartoon, childish, "


# ── Logger dedicado para Ollama ───────────────────────────────────────────

_ollama_logger = None

def _get_logger():
    global _ollama_logger
    if _ollama_logger is None:
        try:
            _backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if _backend_dir not in sys.path:
                sys.path.insert(0, _backend_dir)
            from bm_logger import get_logger
            _ollama_logger = get_logger(
                "ollama",
                log_dir=os.getenv("LOG_DIR", "/logs"),
                redis_url=os.getenv("REDIS_URL"),
            )
        except Exception:
            class _FallbackLogger:
                def __getattr__(self, name):
                    def _log(msg, **kw):
                        t = datetime.datetime.now().strftime("%H:%M:%S")
                        print(f"[Ollama {t}] [{name.upper()}] {msg}", flush=True)
                    return _log
                def step(self, name):
                    class _Ctx:
                        def __enter__(s): return s
                        def __exit__(s, *a): return False
                    return _Ctx()
                def phase(self, t): return self
            _ollama_logger = _FallbackLogger()
    return _ollama_logger


# ── Gemini Teacher (lazy import — no-op si no está configurado) ──────────────
def _get_teacher():
    try:
        from infrastructure.gemini import get_teacher
        return get_teacher()
    except Exception:
        return None


def _get_self_teacher():
    """v58.6: factory equivalente a _get_teacher() pero para SelfTeacher."""
    try:
        from infrastructure.self_teacher import get_self_teacher
        return get_self_teacher()
    except Exception:
        return None


def _get_combined_refine_few_shots(idea_tipo: str, genero: str) -> str:
    """
    v58.6: combina few-shots de Gemini Teacher y Self Teacher para
    refine_prompt. Reemplaza la expresión walrus inline que existía antes
    (frágil para extender) por una función clara que combina ambas fuentes
    — Gemini para contenido normal, Self Teacher para lo que Gemini no
    pudo evaluar por sus propios filtros de safety.
    """
    parts = []
    teacher = _get_teacher()
    if teacher:
        gemini_shots = teacher.get_refine_few_shots(idea_tipo, genero=genero)
        if gemini_shots:
            parts.append(gemini_shots)

    self_teacher = _get_self_teacher()
    if self_teacher:
        self_shots = self_teacher.get_few_shots("refine_prompt", genero=genero)
        if self_shots:
            parts.append(self_shots)

    return "".join(parts) if parts else ""


# ── Lectura profunda del libro completo (v59) ────────────────────────────────
# Antes analyze_book() solo miraba text[:10000] — los primeros ~10.000
# caracteres de CUALQUIER libro, sin importar su longitud real. Para una
# novela de 300.000+ caracteres eso es leer el prólogo y nada más, lo cual
# explica por qué las ideas generadas se sentían repetitivas entre libros
# distintos: el modelo casi nunca llegaba a ver el clímax, el desenlace, o
# los personajes que aparecen a mitad de la historia.
#
# Esta sección reemplaza esa lectura única por una lectura en fragmentos
# distribuidos a lo largo de TODO el texto (inicio, desarrollo, clímax,
# desenlace), cada uno analizado por separado y luego combinados en un solo
# BookAnalysis más rico. De paso, cada fragmento se clasifica por tono, así
# el tono dominante del libro se calcula con evidencia real distribuida en
# vez de depender de la opinión subjetiva del LLM sobre un solo párrafo.

TONE_BUCKETS = [
    "luminoso",     # cálido, esperanzador, familiar, infantil
    "oscuro",       # thriller, horror, denso, perturbador
    "romantico",    # sensual, íntimo, pasional
    "humor",        # cómico, absurdo, irreverente
    "filosofico",   # denso, reflexivo, existencial
    "aventura",     # dinámico, acción, cinematográfico
    "melancolico",  # nostálgico, triste, contemplativo
    "neutral",      # técnico, informativo, sin carga emocional fuerte
]


def _split_into_reading_chunks(text: str, chunk_chars: int = 12000, max_chunks: int = 8) -> list[str]:
    """
    Distribuye fragmentos de lectura a lo largo de TODO el texto, no solo
    al principio. Para libros cortos (que caben en 1 chunk) devuelve el
    texto completo tal cual. Para libros largos, muestrea `max_chunks`
    ventanas de `chunk_chars` repartidas uniformemente desde el inicio
    hasta el final — así el análisis siempre alcanza a "ver" el clímax y
    el desenlace, no solo la introducción.
    """
    text = text or ""
    n = len(text)
    if n <= chunk_chars:
        return [text] if text.strip() else []

    ideal_chunks = math.ceil(n / chunk_chars)
    num_chunks   = max(2, min(ideal_chunks, max_chunks))
    step         = (n - chunk_chars) / (num_chunks - 1)

    # Si el paso entre fragmentos es muy chico comparado con el tamaño del
    # fragmento, los fragmentos terminan casi duplicados (ej: un libro de
    # 12.500 chars con chunk_chars=12000 generaría 2 fragmentos que se
    # solapan en un 92%) — no vale la pena gastar una segunda llamada al LLM
    # para leer casi lo mismo dos veces. En ese caso, un solo fragmento que
    # cubra el máximo posible es más eficiente.
    if step < chunk_chars * 0.25:
        return [text[:chunk_chars].strip()] if text[:chunk_chars].strip() else []

    chunks = []
    for i in range(num_chunks):
        start = int(i * step)
        end   = min(start + chunk_chars, n)
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
    return chunks


def _dedup_keep_order(items: list[str], key_len: int = 40, limit: int = 20) -> list[str]:
    """Deduplica por prefijo normalizado, preservando el orden de aparición."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        key = item.strip().lower()[:key_len]
        if key not in seen:
            seen.add(key)
            result.append(item.strip())
        if len(result) >= limit:
            break
    return result


def _scene_view_lines(scene) -> list[str]:
    """Vista compacta del grafo para el prompt: el LLM razona sobre lo que se
    ve, no sobre ids opacos. Coordenadas en %, porque así se leen y comparan.

    El grafo viene de `compositor_meta`, o sea de la base, así que puede estar
    corrupto (despliegue a medias, migración, restore viejo). Antes de este fix
    esto reventaba: `f"{t.get('x', 0.5):.2f}"` con x="mucho" da ValueError, con
    x=None da TypeError, `nat[1]` con un natural_size de un elemento da
    IndexError, y `l.get(...)` sobre una str da AttributeError. Cada uno
    devolvía un error crudo por RPC y el paso del agente se degradaba a "no
    refinó" sin que nadie supiera por qué. Acá se descarta lo inservible y se
    sigue trabajando sobre lo que sí es válido.
    """
    capas: list[str] = []
    layers_raw = (scene if isinstance(scene, dict) else {}).get("layers")
    if not isinstance(layers_raw, list):
        return capas
    for l in layers_raw:
        if not isinstance(l, dict):
            continue
        if not l.get("visible", True):
            continue
        t = l.get("transform")
        if not isinstance(t, dict):
            t = {}
        nat = l.get("natural_size")
        if not isinstance(nat, (list, tuple)) or len(nat) < 2:
            nat = None
        capas.append(
            f"- id={l.get('id')} | tipo={l.get('kind')} | nombre={str(l.get('name') or '')!r} "
            f"| texto={str(l.get('text') or '')!r} "
            f"| pos={_num(t.get('x'), 0.5):.2f},{_num(t.get('y'), 0.5):.2f} "
            f"| escala={_num(t.get('scale'), 1.0):.2f} | rot={_num(t.get('rotation'), 0.0):.0f} "
            f"| z={l.get('z', 0)} | lado={l.get('side', 'back')}"
            + (f" | tamaño_px={nat[0]}x{nat[1]}" if nat and nat[0] else "")
        )
    return capas


def _num(v, default: float) -> float:
    """Coacciona a float para formatear. Un jsonb corrupto puede traer
    x="mucho", x=None o x={} y el f"{x:.2f}" revienta. Acá se degrada al
    valor por defecto en vez de tumbar la llamada al LLM."""
    if isinstance(v, bool) or v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v) if v == v and abs(v) != float("inf") else default  # NaN/inf
    if isinstance(v, str):
        try:
            n = float(v.strip())
        except (TypeError, ValueError):
            return default
        return n if n == n and abs(n) != float("inf") else default
    return default


def _sanitize_deltas(deltas, layer_ids: set, limit: int = 3) -> list[dict]:
    """Filtra lo que el LLM devuelve hasta quedar en deltas aplicables.

    Un modelo de 7B con contexto creativo no es de fiar como validador de su
    propia salida: se le escapan ids o valores fuera de rango. Como estos deltas
    se aplican solos sobre el grafo que la persona está mirando, acá se aplica
    el principio de "permitido por defecto": si algo no se puede verificar como
    seguro, se descarta. Un ajuste de más no cuesta nada (el siguiente paso
    puede proponerlo); uno mal aplicado arruina la composición sin que nadie
    pueda deshacerlo todavía.
    """
    out: list[dict] = []
    if not isinstance(deltas, list):
        return []
    for d in deltas:
        if not isinstance(d, dict) or len(out) >= limit:
            continue
        if d.get("op") != "update_layer":
            continue
        payload = d.get("payload")
        if not isinstance(payload, dict):
            continue
        lid = payload.get("id")
        # El tipo se valida antes que la pertenencia: un id que venga como
        # lista o diccionario hace fallar el `in` con TypeError, y eso tiraba
        # abajo TODAS las propuestas del agente en vez de descartar la mala.
        if not isinstance(lid, str) or lid not in layer_ids:
            continue
        sets = payload.get("set")
        if not isinstance(sets, dict) or not sets:
            continue

        clean: dict = {}
        t = sets.get("transform")
        if isinstance(t, dict):
            ct = {}
            # El Layer hace merge del transform, así que lo que el modelo no
            # mencione se preserva; acá sólo validamos lo que sí vino.
            for key, lo, hi in (("x", 0.05, 0.95), ("y", 0.05, 0.95),
                                ("scale", 0.3, 2.5), ("rotation", -45.0, 45.0)):
                v = t.get(key)
                if v is None:
                    continue
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    continue
                # NaN/Infinity no son JSON válido: llegan a la persistencia
                # (jsonb los rechaza) y en el mejor caso rompen el render. Un
                # número no finito no es una posición, así que se descarta.
                if not math.isfinite(f):
                    continue
                ct[key] = round(min(max(f, lo), hi), 4)
            if ct:
                clean["transform"] = ct

        for key in ("text", "fill", "name", "visible", "locked"):
            if key in sets and sets[key] is not None:
                v = sets[key]
                if key == "text":
                    if isinstance(v, str) and v.strip() and len(v) <= 80:
                        clean["text"] = v.strip()
                elif key == "visible" or key == "locked":
                    if isinstance(v, bool):
                        clean[key] = v
                elif key == "fill":
                    if isinstance(v, (list, tuple)) and 3 <= len(v) <= 4:
                        try:
                            ch = [float(c) for c in v][:4]
                        except (TypeError, ValueError):
                            pass
                        else:
                            if all(math.isfinite(c) for c in ch):
                                clean["fill"] = ch
                elif key == "name" and isinstance(v, str) and len(v) <= 40:
                    clean["name"] = v

        if not clean:
            continue
        reason = d.get("reason")
        out.append({
            "op": "update_layer",
            "payload": {"id": lid, "set": clean},
            "reason": (reason.strip()[:180] if isinstance(reason, str) and reason.strip()
                       else "ajuste de composición"),
        })
    return out


def _merge_dict_entities(entries: list[dict], name_key: str = "nombre", limit: int = 12) -> list[dict]:
    """
    Combina personajes/escenarios detectados en distintos fragmentos.
    Si el mismo nombre aparece en varios fragmentos, se queda con la
    descripción más larga (normalmente la más rica) y cuenta las menciones
    — más menciones ≈ más central en la historia ≈ mejor candidato para
    protagonizar un diseño.
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        nombre = str(e.get(name_key, "")).strip()
        if not nombre:
            continue
        key = nombre.lower()
        if key not in merged:
            merged[key] = dict(e)
            merged[key]["_menciones"] = 1
            order.append(key)
        else:
            merged[key]["_menciones"] += 1
            # Quedarse con la versión más descriptiva de cada campo
            for field_name, value in e.items():
                existing_value = merged[key].get(field_name, "")
                if isinstance(value, str) and len(value) > len(str(existing_value)):
                    merged[key][field_name] = value

    ranked = sorted(order, key=lambda k: merged[k]["_menciones"], reverse=True)
    return [merged[k] for k in ranked[:limit]]


def _compute_tone(chunk_tones: list[str]) -> tuple[str, dict]:
    """Agrega las clasificaciones de tono de cada fragmento en una
    distribución y un tono dominante. Fail-safe a 'neutral' si no hay datos."""
    valid = [t for t in chunk_tones if t in TONE_BUCKETS]
    if not valid:
        return "neutral", {}
    counts = Counter(valid)
    total  = sum(counts.values())
    distribucion = {tone: round(count / total, 2) for tone, count in counts.most_common()}
    dominante = counts.most_common(1)[0][0]
    return dominante, distribucion


class OllamaLlmAdapter(LlmPort):
    """
    Adaptador concreto para Ollama (local o remoto).
    El modo activo se resuelve en cada llamada via LlmConfigPort,
    por lo que el cambio local↔remote es transparente en caliente.
    """

    def __init__(self, config_port: LlmConfigPort):
        self._config    = config_port
        self._validator = LlmResponseValidator(chat_fn=self._chat)
        L = _get_logger()
        L.info("OllamaLlmAdapter inicializado (con LlmResponseValidator)")

    async def _get_cfg(self) -> OllamaConfig:
        # v59.4: get_config() ahora es async (Redis async debajo)
        return await self._config.get_config()

    async def _chat(self, prompt: str, max_tokens: int = 2000, num_ctx: int = 2048,
                    temperature: float = 0.7, system: str | None = None,
                    model: str | None = None) -> str:
        # BUG-2 FIX: num_ctx es ahora un parámetro por llamada.
        # Default 2048 para prompts cortos (analyze_book, refine_prompt) — libera ~600 MB VRAM.
        # generate_ideas pasa 6144: el análisis expandido + prompt puede superar 2000 tokens
        # de entrada, truncando el contexto y generando JSON incompleto o menos de 15 ideas.
        # FIX BUG-NEW-10: temperature es parámetro; analyze_book usa 0.35, generate_ideas 0.85.
        # v59: system es ahora parámetro — antes SIEMPRE se mandaba la voz de marca oscura/
        # filosófica de MADWAYS, incluso durante el análisis del libro y sin importar su tono.
        # Si no se especifica, cae al SYSTEM genérico por compatibilidad con cualquier llamador viejo.
        L   = _get_logger()
        cfg = await self._get_cfg()
        _model = model or cfg.proposer_model or cfg.model
        headers = {"Content-Type": "application/json"}
        if cfg.token:
            headers["Authorization"] = f"Bearer {cfg.token}"

        body = {
            "model": _model,
            "messages": [
                {"role": "system", "content": system if system is not None else SYSTEM},
                {"role": "user",   "content": prompt},
            ],
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
                # ── Optimizaciones RTX 4050 6 GB ──────────────────────────
                # BUG-2 FIX: num_ctx viene del parámetro por llamada (default 2048).
                # generate_ideas pasa 8192 para acomodar el análisis expandido.
                "num_ctx": num_ctx,
                # num_gpu=99: cargar todas las capas posibles en GPU
                "num_gpu": 99,
                # num_thread: Ryzen 5 8645HS tiene 6C/12T; 6 threads para inferencia
                "num_thread": 6,
                # Flash attention: reduce uso de VRAM en atención ~15%
                "use_mlock": False,
                "f16_kv": True,       # KV cache en fp16 — menos VRAM, misma calidad
            },
            "keep_alive": -1,  # mantener en VRAM — el worker llama unload_ollama() explícitamente al terminar
        }

        L.info(f"Chat → modo={cfg.mode.value}  url={cfg.url}  model={_model}  max_tokens={max_tokens}  temperature={temperature}")
        L.debug(f"Prompt ({len(prompt)} chars): {prompt[:300]}...")

        import time
        t0 = time.monotonic()
        # FIX BUG-NEW-12: usar timeouts separados — connect corto (5s), read largo (600s)
        timeout = httpx.Timeout(connect=5.0, read=600.0, write=30.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"{cfg.url}/api/chat", headers=headers, json=body)
            r.raise_for_status()

        elapsed = time.monotonic() - t0
        content = r.json()["message"]["content"]
        L.ok(f"Respuesta recibida en {elapsed:.1f}s — {len(content)} chars")
        L.debug(f"Respuesta (primeros 400 chars): {content[:400]}")
        return content

    @staticmethod
    def _parse_json(raw: str, fallback):
        for pat in [r'\[[\s\S]*\]', r'\{[\s\S]*\}']:
            m = re.search(pat, raw)
            if m:
                try:
                    return json.loads(m.group())
                except Exception:
                    pass
        return fallback

    # ── LlmPort implementation ─────────────────────────────────────────────

    async def analyze_book(
        self,
        text: str,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> BookAnalysis:
        """
        v59: lee el libro COMPLETO en fragmentos distribuidos a lo largo de
        todo el texto (antes solo se leían los primeros 10.000 caracteres,
        sin importar cuán largo fuera el libro). Cada fragmento se analiza
        por separado y se combinan los resultados en un solo BookAnalysis.

        progress_callback(fragmento_actual, total_fragmentos) se llama tras
        cada fragmento procesado, para que el worker pueda reportar progreso
        real durante un análisis que ahora toma varias llamadas al LLM.
        """
        L = _get_logger()
        L.phase("ANALYZE_BOOK — Ollama (lectura multi-fragmento)")

        chunks = _split_into_reading_chunks(text, chunk_chars=12000, max_chunks=8)
        if not chunks:
            L.warn("analyze_book: texto vacío tras extracción — devolviendo análisis vacío")
            return BookAnalysis.empty()

        total_chars = len(text)
        covered_chars = sum(len(c) for c in chunks)
        L.info(
            f"Lectura profunda: {len(chunks)} fragmentos de hasta 12.000 chars, "
            f"cubriendo ~{covered_chars}/{total_chars} chars distribuidos en todo el libro "
            f"({round(100 * covered_chars / max(total_chars, 1))}%)"
        )

        chunk_results: list[dict] = []
        last_error: Exception | None = None
        for i, chunk in enumerate(chunks, 1):
            with L.step(f"llm_analyze_chunk_{i}/{len(chunks)}"):
                try:
                    d = await self._analyze_chunk(chunk, chunk_index=i, total_chunks=len(chunks))
                    chunk_results.append(d)
                except Exception as e:
                    # Un fragmento fallido no debe tirar todo el análisis —
                    # seguimos con los demás y agregamos lo que sí funcionó.
                    last_error = e
                    L.warn(f"Fragmento {i}/{len(chunks)} falló, se omite: {e}")
            if progress_callback:
                try:
                    progress_callback(i, len(chunks))
                except Exception:
                    pass

        if not chunk_results:
            # v59.1: si TODOS los fragmentos fallaron (ej: Ollama caído, modelo
            # mal configurado, timeout de red), antes esto seguía de largo con
            # un BookAnalysis vacío — el libro terminaba "analizado" pero sin
            # personajes/escenarios/nada, y el fallo real quedaba escondido.
            # Ahora se levanta un error claro y accionable.
            raise RuntimeError(
                f"No se pudo leer el libro: los {len(chunks)} fragmentos fallaron al "
                f"analizarse con el LLM. Último error: {last_error}"
            )

        with L.step("aggregate_analysis"):
            analysis = self._aggregate_chunks(chunk_results, chunks_analizados=len(chunks),
                                               cobertura_pct=round(100 * covered_chars / max(total_chars, 1), 1))
            L.ok(
                f"Análisis completo — título='{analysis.titulo}'  personajes={len(analysis.personajes)}  "
                f"escenarios={len(analysis.escenarios)}  frases={len(analysis.frases_iconicas)}  "
                f"tono_dominante='{analysis.tono_dominante}'  cobertura={analysis.cobertura_pct}%"
            )
        return analysis

    async def _analyze_chunk(self, text_chunk: str, chunk_index: int, total_chunks: int) -> dict:
        """Extrae elementos narrativos de UN fragmento del libro, con clasificación de tono."""
        _JSON_SCHEMA = (
            '{\n'
            '  "titulo": "título o Desconocido (solo si aparece en este fragmento)",\n'
            '  "autor": "autor o Desconocido (solo si aparece en este fragmento)",\n'
            '  "genero": "género literario (novela, thriller, erótica, horror, sci-fi, infantil, etc.)",\n'
            '  "epoca": "época o período (contemporáneo, medieval, futuro, etc.)",\n'
            '  "temas": ["tema principal 1", "tema 2", "tema 3"],\n'
            '  "mood": "descripción del tono emocional y atmosfera de ESTE fragmento",\n'
            '  "tono_fragmento": "una sola palabra de esta lista: '
            + "|".join(TONE_BUCKETS) + '",\n'
            '  "paleta_sugerida": ["#hex1", "#hex2", "#hex3"],\n'
            '  "personajes": [\n'
            '    {"nombre": "nombre", "descripcion": "personalidad/rol en la historia", "visual": "descripción física visual detallada para ilustrar"}\n'
            '  ],\n'
            '  "escenarios": [\n'
            '    {"nombre": "nombre del lugar", "descripcion": "qué ocurre aquí", "atmosfera": "descripción visual/sensorial del lugar"}\n'
            '  ],\n'
            '  "situaciones": ["momento narrativo clave 1", "situación intensa 2", "escena memorable 3"],\n'
            '  "acciones": ["acción icónica 1", "verbo/acción recurrente 2", "gesto característico 3"],\n'
            '  "frases_iconicas": ["frase memorable del libro 1", "cita poderosa 2", "diálogo icónico 3"],\n'
            '  "simbolos": ["objeto/símbolo recurrente 1", "elemento visual icónico 2"],\n'
            '  "imagenes_iconicas": ["escena visual más potente 1", "imagen mental más fuerte 2"],\n'
            '  "citas": ["cita textual 1", "cita textual 2"]\n'
            '}'
        )
        posicion = (
            "inicio de la historia" if chunk_index == 1
            else "final/desenlace de la historia" if chunk_index == total_chunks
            else f"desarrollo de la historia (parte {chunk_index} de {total_chunks})"
        )
        _PROMPT = (
            "Eres un experto en literatura, análisis narrativo y diseño visual para merchandising literario. "
            "Tu rol es extraer elementos narrativos y visuales del texto para uso en diseño gráfico de autor. "
            "Documenta todos los elementos con el mismo rigor con que lo haría un editor literario o curador "
            "de arte — sin suavizar ni el tono ni el contenido, sea cual sea.\n\n"
            f"Este fragmento corresponde al {posicion} de un libro más largo. "
            "Analiza SOLO lo que aparece en este fragmento — no inventes lo que no está.\n\n"
            "TEXTO:\n---\n" + text_chunk + "\n---\n\n"
            "Extrae los elementos narrativos y visuales de ESTE FRAGMENTO con máximo detalle.\n"
            "Para personajes: incluye descripción física detallada útil para ilustración.\n"
            "Para escenarios: describe la atmósfera visual, colores, texturas.\n"
            "Para situaciones/acciones: incluye las más intensas, icónicas o memorables tal como aparecen aquí.\n"
            "Para tono_fragmento: clasifica el tono real de ESTE fragmento — un libro puede tener partes "
            "luminosas y partes oscuras; no fuerces un tono que no corresponde a este pasaje específico.\n"
            "Responde SOLO con el JSON (sin markdown ni texto extra):\n"
            + _JSON_SCHEMA
        )
        return await self._validator.call_with_validation(
            prompt        = _PROMPT,
            expected_type = dict,
            max_tokens    = 2000,
            max_retries   = 2,
            temperature   = 0.35,  # baja temp para JSON estructurado preciso
            system        = ANALYSIS_SYSTEM,  # v59: neutral, no la voz de marca — ver comentario arriba
        )

    def _aggregate_chunks(self, chunk_results: list[dict], chunks_analizados: int,
                           cobertura_pct: float) -> BookAnalysis:
        """Combina las extracciones de todos los fragmentos en un solo BookAnalysis."""
        if not chunk_results:
            return BookAnalysis.empty()

        # Título/autor: primero que aparezca no-vacío/no-"Desconocido" (normalmente en el primer fragmento)
        titulo = next((d.get("titulo") for d in chunk_results
                       if d.get("titulo") and d["titulo"] != "Desconocido"), "Desconocido")
        autor  = next((d.get("autor") for d in chunk_results
                       if d.get("autor") and d["autor"] != "Desconocido"), "Desconocido")

        # Género/época: voto mayoritario entre fragmentos que sí opinaron
        generos = [d.get("genero", "") for d in chunk_results if d.get("genero")]
        epocas  = [d.get("epoca",  "") for d in chunk_results if d.get("epoca")]
        genero  = Counter(generos).most_common(1)[0][0] if generos else ""
        epoca   = Counter(epocas).most_common(1)[0][0] if epocas else ""

        # Temas: agregados y ordenados por cuántos fragmentos los mencionan
        # (un tema que aparece en varios fragmentos es más central que uno
        # que solo se menciona una vez).
        all_temas: list[str] = []
        for d in chunk_results:
            all_temas.extend([t for t in d.get("temas", []) if isinstance(t, str)])
        tema_counts = Counter(t.strip().lower() for t in all_temas if t.strip())
        temas_ordenados = []
        seen_temas = set()
        for t in all_temas:
            k = t.strip().lower()
            if k and k not in seen_temas:
                seen_temas.add(k)
                temas_ordenados.append(t.strip())
        temas_ordenados.sort(key=lambda t: tema_counts.get(t.strip().lower(), 0), reverse=True)

        # Mood: combinar descripciones de cada fragmento (evita perder matices
        # de partes distintas del libro que un solo mood global aplanaría)
        moods = _dedup_keep_order([d.get("mood", "") for d in chunk_results], limit=len(chunk_results))
        mood_combinado = " · ".join(moods[:4])

        # Tono dominante — evidencia real distribuida en todo el libro, no
        # la opinión subjetiva de un solo párrafo inicial.
        tono_dominante, tono_distribucion = _compute_tone(
            [d.get("tono_fragmento", "") for d in chunk_results]
        )

        # Paleta: agregada y deduplicada
        all_paleta: list[str] = []
        for d in chunk_results:
            all_paleta.extend([p for p in d.get("paleta_sugerida", []) if isinstance(p, str)])
        paleta = _dedup_keep_order(all_paleta, key_len=7, limit=8)

        # Personajes/escenarios: merge por nombre, rankeados por menciones
        all_personajes = [p for d in chunk_results for p in d.get("personajes", []) if isinstance(p, dict)]
        all_escenarios = [e for d in chunk_results for e in d.get("escenarios", []) if isinstance(e, dict)]
        personajes = _merge_dict_entities(all_personajes, limit=12)
        escenarios = _merge_dict_entities(all_escenarios, limit=8)
        # Quitar la clave interna de conteo — es un detalle de implementación
        # de la agregación, no debería filtrarse a la BD ni a la API/Flutter.
        for _p in personajes:
            _p.pop("_menciones", None)
        for _e in escenarios:
            _e.pop("_menciones", None)

        # Listas simples: agregadas, deduplicadas, con más margen que antes
        # (antes el análisis de un solo fragmento tenía un techo natural bajo;
        # con hasta 8 fragmentos hay mucho más material real del libro para elegir).
        situaciones     = _dedup_keep_order([s for d in chunk_results for s in d.get("situaciones", [])], limit=20)
        acciones        = _dedup_keep_order([a for d in chunk_results for a in d.get("acciones", [])], limit=16)
        frases_iconicas = _dedup_keep_order([f for d in chunk_results for f in d.get("frases_iconicas", [])], key_len=60, limit=16)
        simbolos        = _dedup_keep_order([s for d in chunk_results for s in d.get("simbolos", [])], limit=16)
        imagenes        = _dedup_keep_order([i for d in chunk_results for i in d.get("imagenes_iconicas", [])], key_len=60, limit=12)
        citas           = _dedup_keep_order([c for d in chunk_results for c in d.get("citas", [])], key_len=60, limit=10)

        return BookAnalysis(
            titulo=titulo, autor=autor, genero=genero, epoca=epoca,
            temas=temas_ordenados[:10],
            imagenes_iconicas=imagenes, citas=citas,
            mood=mood_combinado, paleta_sugerida=paleta,
            personajes=personajes, escenarios=escenarios,
            situaciones=situaciones, acciones=acciones,
            frases_iconicas=frases_iconicas, simbolos=simbolos,
            tono_dominante=tono_dominante, tono_distribucion=tono_distribucion,
            chunks_analizados=chunks_analizados, cobertura_pct=cobertura_pct,
        )

    async def generate_ideas(self, analysis: BookAnalysis, client_brief: str | None = None, blueprint=None, narrative_seeds_section: str | None = None, technical_section: str | None = None, brief: dict | None = None) -> list[DesignIdea]:
        cfg = await self._get_cfg()
        _proposer_model = cfg.proposer_model or None  # FASE 2: qwen2.5:7b para el paso de ideas
        L = _get_logger()
        L.phase("GENERATE_IDEAS — Ollama")
        # BUG-1 FIX: usar getattr para campos nuevos (genero/epoca) que no existen
        # en objetos BookAnalysis deserializados de Redis antes de la v31.
        # El acceso directo .genero lanzaba AttributeError en libros ya analizados.
        #
        # BUG-3 FIX: truncar listas antes de serializar para que el JSON del análisis
        # no exceda el contexto disponible. Con libros ricos (muchos personajes,
        # frases, escenarios) el json.dumps completo podía superar los 2000 tokens
        # solo en el contexto de entrada, dejando sin espacio al prompt y las ideas.
        # Límites elegidos: suficientes para buenas ideas, seguros dentro de 6144 ctx.
        analysis_dict = {
            "titulo": analysis.titulo, "autor": analysis.autor,
            "genero": getattr(analysis, "genero", ""),   # BUG-1: getattr, no .genero
            "epoca":  getattr(analysis, "epoca",  ""),   # BUG-1: getattr, no .epoca
            "temas": analysis.temas[:8],                  # BUG-3: máx 8 temas
            "mood": analysis.mood,
            # v59: tono_dominante calculado en analyze_book agregando la lectura
            # completa del libro — reemplaza el heurístico de palabras sueltas
            # que se usaba antes para decidir si el libro es luminoso/oscuro.
            "tono_dominante": getattr(analysis, "tono_dominante", ""),
            "paleta_sugerida": analysis.paleta_sugerida[:5],
            # v59: topes subidos — con lectura multi-fragmento (hasta 8 fragmentos
            # de todo el libro) hay mucho más material real disponible que antes
            # (que solo venía de los primeros 10.000 caracteres). Los topes viejos
            # descartaban casi toda la ganancia de la lectura profunda antes de
            # que llegara siquiera al prompt de generación de ideas.
            "personajes":      analysis.personajes[:10],       # antes 6
            "escenarios":      analysis.escenarios[:6],        # antes 4
            "situaciones":     analysis.situaciones[:12],      # antes 6
            "acciones":        analysis.acciones[:10],         # antes 6
            "frases_iconicas": analysis.frases_iconicas[:12],  # antes 8
            "simbolos":        analysis.simbolos[:10],         # antes 6
            "imagenes_iconicas": analysis.imagenes_iconicas[:6],  # antes 4
            "citas":           analysis.citas[:6],             # antes 4
        }
        # ── Brief del cliente ─────────────────────────────────────────────────
        # FIX: el brief se inyecta AL INICIO del prompt (primacía) y se reformula
        # como directiva técnica de diseño para evitar filtros RLHF del modelo local.
        # Si el brief está vacío pero el libro es adulto/erótico, se inyecta uno automático.

        _genero_lower = getattr(analysis, "genero", "").lower()
        _temas_lower  = " ".join(analysis.temas).lower() if analysis.temas else ""
        _is_adult     = any(kw in _genero_lower + _temas_lower for kw in [
            "erótic", "erotic", "adult", "sexual", "explicit", "kamasutra", "bdsm",
            "oscur", "dark", "horror", "gore", "violent", "perturb",
        ])

        _effective_brief = (client_brief or "").strip()

        # Auto-brief para contenido adulto si no hay brief explícito
        if not _effective_brief and _is_adult:
            _effective_brief = (
                "Proyecto de estudio de diseño gráfico independiente. "
                "Estilo: arte de autor sin autocensura — ilustración figurativa intensa, surrealismo oscuro, "
                "simbolismo provocador, humor negro, sensualidad artística. "
                "Explota los elementos narrativos más potentes y memorables del libro. "
                "Resultado final: gráficos para estampar en ropa de colección para adultos."
            )
            L.info("Auto-brief inyectado: contenido adulto detectado en el análisis")

        brief_section = (
            f"DIRECTIVA DE DISEÑO (prioridad absoluta sobre cualquier otra consideración):\n"
            f"{_effective_brief}\n"
            f"Aplica esta directiva en CADA una de las ideas generadas. "
            f"Si la directiva pide estética específica, colores, público o tono, es mandatorio.\n\n"
        ) if _effective_brief else ""

        if _effective_brief:
            L.info(f"Brief activo ({len(_effective_brief)} chars): {_effective_brief[:150]}")
        else:
            L.info("Sin brief de cliente — generando con criterio creativo libre")

        # ── FASE 0 brain/diseño: brief estructurado (BriefSpec) ─────────────
        # Aplicación MÍNIMA y sin riesgo: n_ideas (capa), mood (override de
        # sistemas), tecnicas+vetos (whitelist / prohibiciones). angulos/
        # positions/paleta solo se persisten y loguean pendientes (F2/F3).
        _brief_n_target = 15  # default idéntico al contrato previo
        _brief_tono     = None
        _brief_paleta   = None
        _brief_tec      = None
        _brief_vetos    = None
        _brief_angulos  = None
        _brief_positions = None
        if brief:
            if isinstance(brief, dict):
                _brief_n_target = brief.get("n_ideas") or _brief_n_target
                _brief_tono     = brief.get("mood") or None
                _brief_paleta   = brief.get("paleta") or None
                _brief_tec      = brief.get("tecnicas") or None
                _brief_vetos    = brief.get("vetos") or None
                _brief_angulos  = brief.get("angulos") or None
                _brief_positions = brief.get("positions") or None
            _pending = []
            if _brief_angulos:
                # FASE 2: los ángulos del brief (subset canónico) restringen la
                # rotación; etiquetas inválidas se dropean con warn, no fallan.
                _valid_brief_angles = [a for a in _brief_angulos if canonical_angulo(a) == a]
                if len(_valid_brief_angles) != len(_brief_angulos):
                    L.warn(f"Brief F2: ángulos inválidos dropeados: {set(_brief_angulos) - set(_valid_brief_angles)}")
                _brief_angulos = _valid_brief_angles or None
                if _brief_angulos:
                    L.info(f"Brief F2: rotación de ángulos restringida a {_brief_angulos}")
            if _brief_positions:
                _pending.append("positions→F3")
            if _brief_paleta:
                # FASE 2: paleta forzada (máx 4 hex validados por BriefSpec en el router).
                L.info(f"Brief F2: paleta forzada → {_brief_paleta}")
            if _brief_tono:
                L.info(f"Brief F0: mood override de tono → {_brief_tono!r}")
            if _pending:
                L.info(f"Brief: campos persistidos, integración pendiente: {', '.join(_pending)}")
            L.info(f"Brief: n_ideas objetivo = {_brief_n_target}")

        # Restricciones estructurales del brief (whitelist de técnicas + vetos).
        _structured_constraints = ""
        if _brief_tec or _brief_vetos:
            _c: list[str] = []
            if _brief_tec:
                _c.append(
                    "TÉCNICAS DE ILUSTRACIÓN (usá SOLO estas, nada fuera de la lista): "
                    + ", ".join(_brief_tec)
                )
            if _brief_vetos:
                _c.append(
                    "PROHIBIDO (NO incluyas NINGUNO de estos objetos/frases en ninguna idea): "
                    + ", ".join(_brief_vetos)
                )
            _structured_constraints = (
                "RESTRICCIONES DE COLECCIÓN (prioridad absoluta, están por encima "
                "de cualquier otra directiva estética):\n" + "\n".join(_c) + "\n\n"
            )
            L.info(f"Brief F0: restricciones de colección activas ({len(_structured_constraints)} chars)")

        # FASE 2: paleta del brief inyectada como colores forzados (trivial: solo
        # restringe la paleta; si no es una lista de hex, se desactiva y se loguea).
        _paleta_constraint = ""
        if _brief_paleta:
            _valid_hex = [c for c in _brief_paleta if isinstance(c, str) and c.startswith("#") and len(c) in (4, 7)]
            if len(_valid_hex) == len(_brief_paleta) and _valid_hex:
                _paleta_constraint = (
                    "PALETA OBLIGATORIA (usá EXCLUSIVAMENTE estos colores en 'paleta' "
                    "y 'prompt_en', no agregues otros): " + ", ".join(_valid_hex) + "\n\n"
                )
                L.info(f"Brief F2: paleta forzada inyectada ({len(_paleta_constraint)} chars)")
            else:
                L.warn(f"Brief F2: paleta descartada (hex inválidos): {_brief_paleta}")

        # FIX-RESEARCH: preparar sección de web research si está disponible
        research_section = ""
        _web_research_dict = getattr(analysis, "web_research", None)
        if _web_research_dict:
            try:
                from infrastructure.web_research import BookResearch as _BookResearch
                _research_obj = _BookResearch.from_dict(_web_research_dict)
                research_section = _research_obj.to_prompt_section()
                if research_section:
                    L.info(f"Web research inyectado en prompt ({len(research_section)} chars)")
                else:
                    L.info("Web research presente pero vacío — no se inyecta")
            except Exception as _re:
                L.warn(f"No se pudo deserializar web_research (no crítico): {_re}")

        with L.step("llm_generate_ideas"):
            L.info(f"Generando ideas para '{analysis.titulo}' por '{analysis.autor}'")
            # ── v46: Selector automático de tipo de gráfico con mayor potencial comercial ──
            # Analiza el material del libro y decide qué combinación de tipos de gráfico
            # tiene más potencial de venta, en lugar de dejar esa decisión al LLM sin guía.
            def _select_commercial_types(analysis_dict: dict) -> str:
                """
                Selecciona los tipos de gráfico con más potencial para MADWAYS
                según las señales REALES del libro. Cada tipo tiene voz propia.

                v58.8 FIX: la versión anterior agregaba "Retrato con carga
                filosófica" (grabado/xilografía oscura) con solo detectar
                >=2 personajes, y "Símbolo con densidad semántica" con solo
                >=2 símbolos — condiciones que CASI CUALQUIER novela cumple,
                sin importar si es un libro infantil luminoso, una novela
                romántica o un thriller. Resultado: el mismo combo de tipos
                oscuros/filosóficos se repetía libro tras libro
                independientemente del tono real (confirmado con "El Jardín
                Secreto" generando "Cráneo Dialéctico" y "Anatomía del
                Engaño" — diagramas anatómicos perturbadores para una
                novela infantil de sanación y jardines).

                Ahora la selección requiere que el TONO detectado coincida
                con el tipo de gráfico — un libro luminoso/familiar nunca
                dispara grabados anatómicos o símbolos "disidentes", tiene
                su propio set de tipos apropiados.
                """
                # v58.8 FIX: conversión defensiva a str — los campos pueden
                # venir como dicts (ej. personajes=[{"nombre":"Sócrates",...}]) y
                # ".join()" o ".lower()" explotan con "expected str, dict found".
                def _to_str(v) -> str:
                    if isinstance(v, dict):
                        return str(v.get("nombre") or v.get("name") or v.get("valor") or list(v.values())[0] if v else "")
                    return str(v) if v is not None else ""

                genero     = (analysis_dict.get("genero") or "").lower()
                temas      = [_to_str(t).lower() for t in (analysis_dict.get("temas") or [])]
                mood       = (analysis_dict.get("mood") or "").lower()
                personajes = analysis_dict.get("personajes") or []
                escenarios = analysis_dict.get("escenarios") or []
                citas      = [_to_str(c) for c in (analysis_dict.get("citas") or [])]
                simbolos   = [_to_str(s) for s in (analysis_dict.get("simbolos") or [])]
                temas_str  = " ".join(temas)
                texto_tono = f"{mood} {genero} {temas_str}"

                tiene_personajes_fuertes  = len(personajes) >= 2
                tiene_escenarios_visuales = len(escenarios) >= 1
                tiene_citas_memorables    = len(citas) >= 2
                tiene_simbolos            = len(simbolos) >= 2

                # v58.8: detección de tono — mutuamente más específica.
                # El orden importa: se evalúa primero si hay señales CLARAS
                # de un tono, antes de caer a categorías oscuras por defecto.
                es_oscuro     = any(w in texto_tono for w in ["oscuro","dark","horror","thriller","angustia","muerte","terror","noir","perturbador","macabro"])
                es_erotico    = any(w in texto_tono for w in ["erótic","erotic","sensual","adult"])
                es_filosofico = any(w in texto_tono for w in ["filosof","existenci","absurd","nihil","ideolog"]) and not any(
                    w in texto_tono for w in ["infantil","niños","niñez","family","familiar","esperanza","sanación","sanacion"]
                )
                es_scifi      = any(w in texto_tono for w in ["sci-fi","ciencia ficción","cyberpunk","distop","futur","tecnolog"])
                es_clasico    = any(w in texto_tono for w in ["clásico","classic","siglo","grieg","roman","renacim","medieval"])
                # v58.8 NUEVO: tonos luminosos/cálidos que antes no existían como
                # categoría — sin esto, todo libro sin tono oscuro explícito caía
                # igual en "Retrato con carga filosófica" por defecto.
                es_luminoso   = any(w in texto_tono for w in [
                    "infantil","niños","niñez","family","familiar","esperanza","sanación","sanacion",
                    "ternura","amistad","crecimiento personal","superación","superacion","aventura juvenil",
                    "cálido","calido","tierno","inocencia","magia cotidiana","naturaleza","jardín","jardin"
                ])
                es_romantico  = any(w in texto_tono for w in ["romance","romántic","romantic","amor","pareja"]) and not es_erotico

                tipos_prioritarios = []
                tipos_secundarios  = []

                # v58.8: "Retrato con carga filosófica" (grabado oscuro) ahora
                # SOLO se activa si hay personajes fuertes Y el libro tiene un
                # tono que lo justifique (oscuro/filosófico/clásico) — no por
                # defecto con solo tener >=2 personajes.
                if tiene_personajes_fuertes and (es_oscuro or es_filosofico or es_clasico):
                    tipos_prioritarios.append(
                        "Retrato con carga filosófica — el personaje como arquetipo, no como retrato. "
                        "Técnica de grabado o xilografía. La expresión revela más que la trama."
                    )
                elif tiene_personajes_fuertes and es_luminoso:
                    tipos_prioritarios.append(
                        "Retrato entrañable — el personaje capturado en un gesto cálido y reconocible. "
                        "Técnica de ilustración suave (acuarela, línea orgánica, color vivo). "
                        "Transmite calidez, no misterio ni tensión."
                    )
                elif tiene_personajes_fuertes:
                    tipos_prioritarios.append(
                        "Retrato de personaje — rasgo distintivo del personaje llevado a composición gráfica. "
                        "Técnica acorde al tono general del libro, ni oscura ni infantil por defecto."
                    )

                if tiene_citas_memorables:
                    tipos_prioritarios.append(
                        "Tipografía como arquitectura — la frase más representativa del libro tratada "
                        "como objeto gráfico. Las letras tienen forma, peso, tensión propia del tono del libro."
                    )

                # v58.8: "Símbolo con densidad semántica" (lenguaje de "disidente",
                # tono conspirativo) ahora requiere tono oscuro/filosófico real,
                # no solo tener >=2 símbolos extraídos (que aplica a casi todo).
                if tiene_simbolos and (es_filosofico or es_oscuro):
                    tipos_prioritarios.append(
                        "Símbolo con densidad semántica — un objeto del libro recontextualizado visualmente. "
                        "Que solo tenga sentido para quien lo leyó, pero que sea visualmente impactante para cualquiera."
                    )
                elif tiene_simbolos and es_luminoso:
                    tipos_prioritarios.append(
                        "Símbolo entrañable — un objeto o elemento recurrente del libro (no oscuro, no "
                        "'disidente') ilustrado con calidez. Botánico, doméstico, cotidiano — evoca "
                        "nostalgia y cariño, no misterio ni inquietud."
                    )
                elif tiene_simbolos:
                    tipos_secundarios.append(
                        "Símbolo recurrente — un objeto o motivo que aparece varias veces en el libro, "
                        "ilustrado con un tratamiento gráfico acorde al tono general (no necesariamente oscuro)."
                    )

                if es_scifi:
                    tipos_prioritarios.append(
                        "Diagrama tecno-orgánico — fusión de anatomía y mecánica, como un manual técnico "
                        "de algo que no debería existir. Estética de archivo científico degradado."
                    )

                if es_oscuro:
                    tipos_secundarios.append(
                        "Horror cotidiano — algo que a primera vista parece normal hasta que lo analizas. "
                        "El perturbador detalle oculto que define la obra. Composición casi clínica."
                    )

                if es_filosofico:
                    tipos_secundarios.append(
                        "Dualidad visual — dos fuerzas o conceptos del libro en tensión visual directa. "
                        "Sin metáforas fáciles. La composición ES el argumento filosófico."
                    )

                if es_clasico:
                    tipos_prioritarios.append(
                        "Grabado reinterpretado — ilustración de archivo histórico del período del libro "
                        "tratada con sensibilidad contemporánea. El contraste entre época y estética actual."
                    )

                if tiene_escenarios_visuales:
                    tipos_secundarios.append(
                        "Escenario comprimido — el lugar más icónico del libro destilado en tres elementos. "
                        "No un paisaje — una síntesis visual que evoca el mundo del libro, con el tono "
                        "(cálido, oscuro, neutro) que ese mundo realmente tiene."
                    )

                if es_erotico:
                    tipos_prioritarios.append(
                        "Tensión sensorial — sugerencia elegante, no exposición. "
                        "La composición insinúa más de lo que muestra. Arte erótico de autor."
                    )

                if es_romantico:
                    tipos_prioritarios.append(
                        "Gesto íntimo — un momento o detalle físico pequeño (manos, mirada, objeto "
                        "compartido) que condensa la relación central del libro. Cálido, no oscuro."
                    )

                # v58.8: bloque luminoso dedicado — antes no existía ninguna
                # categoría diseñada para libros familiares/infantiles/esperanzadores.
                if es_luminoso:
                    tipos_prioritarios.append(
                        "Naturaleza ilustrada con narrativa — flora/fauna o elemento natural del libro "
                        "tratado como botánica de autor, con un detalle pequeño que cuenta la historia "
                        "(una puerta escondida entre hojas, una llave en una rama). Cálido, detallado, "
                        "sin ningún elemento perturbador o clínico."
                    )

                # Siempre: una idea que solo un fan entendería — pero el lenguaje
                # se adapta al tono (v58.8: antes decía "anti-merch", lenguaje que
                # no encaja con libros infantiles/luminosos)
                if es_oscuro or es_filosofico:
                    tipos_secundarios.append(
                        "Detalle insider — algo tan específico del libro que parece un código secreto para "
                        "quien lo leyó. Cuanto más específico, más deseable."
                    )
                else:
                    tipos_secundarios.append(
                        "Detalle insider — un guiño específico del libro que solo un lector reconocería "
                        "(un objeto, una frase, un gesto), tratado con el mismo tono cálido o neutro del libro."
                    )

                if not tipos_prioritarios:
                    tipos_prioritarios = [
                        "Composición con jerarquía editorial — elemento central dominante que se entiende sin contexto",
                        "Gráfico de autor — técnica visible, no foto-realismo — que sea claramente hecho a mano",
                    ]

                lineas = ["TIPOS DE GRÁFICO CON POTENCIAL MADWAYS PARA ESTE LIBRO (prioriza estos):"]
                for t in tipos_prioritarios:
                    lineas.append(f"  — {t}")
                if tipos_secundarios:
                    lineas.append("TIPOS SECUNDARIOS (al menos 2 de estos):")
                    for t in tipos_secundarios:
                        lineas.append(f"  — {t}")

                return "\n".join(lineas)

            # ── Modo de composición desde el blueprint ─────────────────────────
            _COMPOSITION_DESCRIPTIONS = {
                "centered_icon":   (
                    "CENTERED ICON — gráfico único, centrado, poderoso. "
                    "El sujeto domina el espacio. Limpio, sin ruido. "
                    "Funciona porque la fuerza está en UN solo elemento bien elegido."
                ),
                "text_over_art":   (
                    "TEXT OVER ART — tipografía ENORME como capa dominante que ocupa 60-70% del canvas. "
                    "El gráfico se integra dentro o detrás del texto — no son separados. "
                    "Las letras y el arte se superponen, se fusionan, se invaden mutuamente. "
                    "Piensa: DRIFTING en letras grandes distressed con el casco emergiendo desde atrás."
                ),
                "art_bleeds_text": (
                    "ART BLEEDS TEXT — el arte ROMPE los bordes del texto, sangra sobre él, lo invade. "
                    "El texto tiene efecto dripping, crack, distorsión o corrosión. "
                    "El gráfico es más grande que el espacio que el texto le da — se desborda. "
                    "Piensa: ángel de mármol que emerge y aplasta las letras detrás de él."
                ),
                "full_bleed":      (
                    "FULL BLEED — la ilustración cubre TODO el canvas. No hay fondo neutro. "
                    "La textura, el color, la atmósfera son parte integral del diseño. "
                    "El gráfico respira por toda la prenda. "
                    "Piensa: vikingo con runas que ocupa hasta las costuras."
                ),
                "split_diptych":   (
                    "SPLIT DIPTYCH — dos elementos en tensión visual fuerte, divididos espacialmente. "
                    "No son complementarios — están en conflicto deliberado. "
                    "La línea de división es parte del diseño. Cada mitad tiene su propio peso. "
                    "Piensa: cerebro vs corazón separados por una línea de precisión."
                ),
                "editorial_stamp": (
                    "EDITORIAL STAMP — tipografía editorial con letter-spacing amplio como elemento dominante. "
                    "El arte es secundario, discreto, sofisticado. "
                    "La potencia está en la tipografía y el espacio negativo. "
                    "Piensa: BALANCE en letras espaciadas con ilustración médica abajo."
                ),
            }

            _blueprint_comp_mode = "centered_icon"
            _comp_mode_desc = ""
            if blueprint is not None:
                try:
                    _blueprint_comp_mode = blueprint.composition_mode.value
                    _comp_mode_desc = _COMPOSITION_DESCRIPTIONS.get(_blueprint_comp_mode, "")
                except Exception:
                    pass

            composition_directive = (
                f"\nMODO DE COMPOSICIÓN PARA ESTE LIBRO (OBLIGATORIO en todas las ideas):\n"
                f"{_comp_mode_desc}\n"
                f"→ Cada idea debe describir en 'composicion' cómo aplica este modo específico.\n"
                f"→ El prompt_en debe construir esta arquitectura espacial explícitamente.\n"
            ) if _comp_mode_desc else ""

            # ── v57: Directivas extendidas del blueprint ──────────────────────────
            # Inyectar zona de impresión, tipografía, color de tela y díptico narrativo
            _v57_section = ""
            if blueprint is not None:
                try:
                    _zone_dir = blueprint.print_zone.to_prompt_directive()
                    _typo_dir = blueprint.typography.to_prompt_directive()
                    _typo_ref = blueprint.typography.example_ref
                    _color_rules = blueprint.garment_color_ctx.get_palette_rules()
                    _ns = blueprint.negative_space
                    _ns_text = (
                        f"Espacio negativo ideal: {int(_ns.get('ideal', 0.3)*100)}% "
                        f"({_ns.get('note', '')})"
                    )
                    _diptych_dir = blueprint.narrative_diptych.to_prompt_directive()
                    _refs = blueprint.anchor_references
                    _anchor = _refs.get("prompt_anchor", "")
                    _brands = ", ".join(_refs.get("brands", []))
                    _artists = ", ".join(_refs.get("artists", []))

                    _v57_section = (
                        f"\n━━━ ESPECIFICACIONES DE DISEÑO v57 (OBLIGATORIO) ━━━\n"
                        f"\nZONA DE IMPRESIÓN: {_zone_dir}\n"
                        f"\nTIPOGRAFÍA: {_typo_dir}"
                        + (f"\n  Referencia: {_typo_ref}" if _typo_ref else "")
                        + f"\n\n{_ns_text}"
                        f"\n\nCOLOR DE TELA: {_color_rules}"
                        + (_diptych_dir if _diptych_dir else "")
                        + (f"\n\nANCLA ESTÉTICA: {_anchor}" if _anchor else "")
                        + (f"\nMarcas de referencia: {_brands}" if _brands else "")
                        + (f"\nArtistas de referencia: {_artists}" if _artists else "")
                        + "\n"
                    )
                    L.info(f"v57 blueprint directives injected ({len(_v57_section)} chars)")
                except Exception as _e57:
                    L.warn(f"v57 directives failed (no crítico): {_e57}")

            # v1 del cerebro técnico: directiva de VIABILIDAD DE PRODUCCIÓN.
            # Reglas extraídas de documentación técnica real (manuales/cursos de
            # estampado, color, prendas, tipografía). Obligan a que las IDEAS sean
            # producibles, no solo creativas.
            _technical_guide = ""
            if technical_section:
                _technical_guide = (
                    "\n━━━ VIABILIDAD DE PRODUCCIÓN (cerebro técnico — OBLIGATORIO) ━━━\n"
                    f"{technical_section}\n"
                    "→ Cada idea del lote DEBE ser producible y tener sentido sobre tela: "
                    "respeta cobertura de tinta, tamaño mínimo de texto, contraste sobre "
                    "el color de la prenda y método de impresión. Si un concepto es "
                    "técnicamente inviable (degradados prohibidos, texto bajo el mínimo "
                    "legible, registro de impresión imposible), REFORMÚLALO dentro de las "
                    "reglas — no lo dejes pasar ni lo descartes sin adaptarlo."
                )
                L.info(f"Cerebro técnico: directiva de producción inyectada en generate_ideas "
                       f"({len(technical_section)} chars)")

            # FIX: commercial_type_guide debe asignarse ANTES de _build_idea_prompt
            commercial_type_guide = _select_commercial_types(analysis_dict)

            # ── Semillas de permutación narrativa + referencias visuales ─────────
            _seeds_block = narrative_seeds_section or ""
            if _seeds_block:
                L.info(f"Contexto creativo disponible ({len(_seeds_block)} chars) — inyectando en prompt")
            else:
                L.info("Sin contexto creativo externo — generando con criterio libre")

            # v58 — Gemini Teacher: inyectar few-shot examples de alta calidad
            # Si hay ejemplos previos evaluados por Gemini, Ollama los recibe como
            # referencia de nivel. Si no hay ejemplos, es un no-op transparente.
            _teacher = _get_teacher()
            _genero_val = str(analysis_dict.get("genero", ""))
            _few_shots_ideas = _teacher.get_few_shots("generate_ideas", genero=_genero_val) if _teacher else ""
            if _few_shots_ideas:
                L.info(f"GeminiTeacher: {len(_few_shots_ideas)} chars de few-shots inyectados en generate_ideas")
                _seeds_block = (_seeds_block + "\n\n" + _few_shots_ideas).strip()

            # v58.3: few-shots de COMPOSICIÓN — enseña a describir distribución
            # espacial con proporciones reales en vez de frases vagas como
            # "composición equilibrada". Distinto del few-shot de ideas general.
            _few_shots_comp = _teacher.get_composition_few_shots(genero=_genero_val) if _teacher else ""
            if _few_shots_comp:
                L.info(f"GeminiTeacher: {len(_few_shots_comp)} chars de few-shots de COMPOSICIÓN inyectados")
                _seeds_block = (_seeds_block + "\n\n" + _few_shots_comp).strip()

            # v58.5: few-shots de COMBINACIÓN — cómo unir 2+ elementos del libro
            # (personaje+símbolo, escenario+objeto) generando tensión visual real
            # en vez de yuxtaponer elementos sin relación entre sí.
            _few_shots_combo = _teacher.get_combination_few_shots(genero=_genero_val) if _teacher else ""
            if _few_shots_combo:
                L.info(f"GeminiTeacher: {len(_few_shots_combo)} chars de few-shots de COMBINACIÓN inyectados")
                _seeds_block = (_seeds_block + "\n\n" + _few_shots_combo).strip()

            # v58.6/v58.7 — Self Teacher: few-shots generados por auto-crítica de
            # Ollama para contenido de intensidad alta (donde Gemini Teacher no
            # puede evaluar por sus propios filtros). Misma DB compartida,
            # categorías "_self_taught" separadas. Se inyectan SIEMPRE junto a
            # los de Gemini — si un género acumuló pocos ejemplos de Gemini pero
            # ya tiene ejemplos self-taught, los recibe igual. No-op transparente
            # si no hay ejemplos. Cubre las 3 dimensiones (ideas, composición,
            # combinación) igual que el lado Gemini, para consistencia completa.
            try:
                from infrastructure.self_teacher import get_self_teacher as _get_st_fs
                _self_teacher_fs = _get_st_fs()
                if _self_teacher_fs:
                    _few_shots_self_ideas = _self_teacher_fs.get_few_shots("generate_ideas", genero=_genero_val)
                    if _few_shots_self_ideas:
                        L.info(f"SelfTeacher: {len(_few_shots_self_ideas)} chars de few-shots de IDEAS auto-enseñados inyectados")
                        _seeds_block = (_seeds_block + "\n\n" + _few_shots_self_ideas).strip()

                    _few_shots_self_comp = _self_teacher_fs.get_few_shots("composition", genero=_genero_val)
                    if _few_shots_self_comp:
                        L.info(f"SelfTeacher: {len(_few_shots_self_comp)} chars de few-shots de COMPOSICIÓN auto-enseñados inyectados")
                        _seeds_block = (_seeds_block + "\n\n" + _few_shots_self_comp).strip()

                    _few_shots_self_combo = _self_teacher_fs.get_few_shots("combination", genero=_genero_val)
                    if _few_shots_self_combo:
                        L.info(f"SelfTeacher: {len(_few_shots_self_combo)} chars de few-shots de COMBINACIÓN auto-enseñados inyectados")
                        _seeds_block = (_seeds_block + "\n\n" + _few_shots_self_combo).strip()
            except Exception as _stf_err:
                L.debug(f"SelfTeacher few-shots injection falló (no crítico): {_stf_err}")

            # FIX v34: estrategia por lotes — genera 8 ideas primero, luego 7 más si es necesario.
            # v45: prompts orientados a composición de merch real (tipografía + jerarquía + textura)
            # v46: selector automático de tipos comerciales inyectado en el prompt
            def _build_idea_prompt(n: int, exclude_nombres: list[str] = [], angle_directives: str = "") -> str:
                exclude_note = (
                    f"\n\nEXCLUYE estas ideas ya generadas (no las repitas): {', '.join(exclude_nombres)}"
                    if exclude_nombres else ""
                )
                # v58.8: construir el contexto de tono del libro ANTES del prompt
                # principal, para que el LLM lo tenga como primera instrucción
                # y no caiga en el default oscuro cuando el libro es luminoso.
                _genero_real  = analysis_dict.get("genero", "")
                _mood_real    = analysis_dict.get("mood", "")
                _titulo_real  = analysis_dict.get("titulo", "Desconocido")
                _temas_raw    = analysis_dict.get("temas", [])[:4]
                # v58.8 FIX: same defensive str conversion — temas can be dicts
                _temas_real   = [(_t.get("nombre") or _t.get("name") or str(_t)) if isinstance(_t, dict) else str(_t) for _t in _temas_raw]

                # v59: usar el tono_dominante YA CALCULADO en analyze_book (agregando
                # la clasificación de tono de cada fragmento leído del libro completo)
                # en vez de adivinar de nuevo con un match de palabras sueltas en
                # genero/mood/temas — ese match es frágil (se le escapa cualquier
                # libro luminoso cuyo mood no contenga literalmente "cálido" o
                # "tierno"). Se mantiene el heurístico viejo SOLO como fallback
                # para análisis guardados en caché antes de que existiera tono_dominante.
                _tono_calculado = analysis_dict.get("tono_dominante", "") or ""
                if _tono_calculado:
                    _es_luminoso = _tono_calculado in ("luminoso", "humor", "aventura")
                    _es_oscuro   = _tono_calculado in ("oscuro", "filosofico")
                    _tono_label  = _tono_calculado.upper()
                else:
                    _texto_tono   = f"{_genero_real} {_mood_real} {' '.join(_temas_real)}".lower()
                    _es_luminoso  = any(w in _texto_tono for w in [
                        "infantil","niños","niñez","family","familiar","esperanza","sanación","sanacion",
                        "ternura","amistad","crecimiento","superación","aventura juvenil","cálido","calido",
                        "tierno","inocencia","magia cotidiana","naturaleza","jardín","jardin"
                    ])
                    _es_oscuro    = any(w in _texto_tono for w in [
                        "oscuro","dark","horror","thriller","angustia","muerte","terror","noir","perturbador"
                    ])
                    _tono_label   = "LUMINOSO/CÁLIDO" if _es_luminoso else ("OSCURO/INTENSO" if _es_oscuro else "NEUTRO")
                _tono_warning = ""
                if _es_luminoso:
                    _tono_warning = (
                        f"\n🌿 TONO DEL LIBRO: {_tono_label} — \"{_titulo_real}\" es un libro {_genero_real} "
                        f"con tono {_mood_real[:80] or 'cálido/esperanzador'}.\n"
                        f"Las ideas DEBEN reflejar ese tono. NINGUNA puede usar registro oscuro, perturbador, "
                        f"clínico, disidente o macabro. Si una idea suena más apropiada para un libro de terror "
                        f"que para este libro específico, es una idea incorrecta — descártala.\n"
                    )
                elif _es_oscuro:
                    _tono_warning = (
                        f"\n🖤 TONO DEL LIBRO: {_tono_label} — \"{_titulo_real}\" es un libro {_genero_real}.\n"
                        f"Las ideas pueden usar registro oscuro/intenso cuando sea auténtico al material.\n"
                    )
                else:
                    _tono_warning = (
                        f"\n📖 TONO DEL LIBRO: {_tono_label} — \"{_titulo_real}\" es un libro {_genero_real}.\n"
                        f"Adapta el registro visual al tono específico de este libro, ni forzadamente oscuro ni forzadamente luminoso.\n"
                    )

                _solo_este_libro_text = SOLO_ESTE_LIBRO + "\n" + _materia_prima_resumen(analysis_dict) + "\n"
                _angle_section = angle_directives or _angle_directives_section(rotacion_angulos(n, _brief_angulos or None))

                return f"""Eres el director creativo de MADWAYS — una marca de merch literario con la filosofía LIVE DIFFERENT.
{_tono_warning}
MADWAYS no hace souvenirs de libros. Hace piezas de colección para lectores que piensan diferente.
ÚNICA pregunta que importa: ¿Alguien en la calle preguntaría de dónde salió esa pieza aunque nunca haya leído el libro?

━━━ PROHIBICIONES ABSOLUTAS (si aparecen, la idea es rechazada) ━━━
✗ Nombres abstractos con sustantivos nobles: "La Cristalización de...", "El Diálogo de...", "La Búsqueda de...", "La Lucha por..."
✗ Imágenes de "una persona con expresión X mirando/reflejando Y" sin más
✗ Cualquier cosa que pueda describirse como "un símbolo flotando sobre fondo negro"
✗ Metáforas del espejo, el cristal o el reflejo como idea principal
✗ Conceptos que necesitan el título del libro para tener sentido visual
✗ Tipografía como elemento decorativo sin peso compositivo real
✗ FIGURA ENCAPUCHADA/CON SOMBRERO DE ESPALDAS frente a luna llena, sol o fuente de luz circular
  — este es EL cliché por defecto de cualquier IA para temas oscuros/misteriosos. PROHIBIDO TOTAL.
✗ Silueta humana genérica sin rasgos distintivos (cualquier libro podría tener esa silueta)
✗ Luna llena, halo circular o "orbe de luz" detrás de una figura como elemento compositivo central
✗ Capa/manto/cloak ondeante como elemento principal de la composición
✗ Cualquier idea que funcionaría IGUAL para un libro de terror, uno de filosofía y uno de fantasía
  — si la idea no usa un detalle ESPECÍFICO de ESTE libro, descártala

{_solo_este_libro_text}
━━━ LO QUE SÍ PRODUCE MADWAYS (adaptado al tono real del libro) ━━━
Para cualquier libro:
✓ Un objeto del libro con tanto significado específico que solo el lector lo entiende
✓ Una composición que funciona a 3 metros (imagen poderosa) Y de cerca (detalle que rewarda)
✓ Un gráfico que podría salir en una editorial de calidad del género del libro

Para libros oscuros/filosóficos/de terror (SOLO estos):
✓ Una escena técnica/anatómica con un detalle que no cuadra
✓ Una imagen que parece de un libro de texto y guarda algo inquietante
✓ Un gráfico que podría salir en una revista de moda oscura Y en un museo de ciencia

Para libros luminosos/familiares/de naturaleza (SOLO estos):
✓ Una ilustración botánica o natural con un detalle narrativo escondido
✓ Un objeto cotidiano del libro con tanto cariño acumulado que se convierte en ícono
✓ Un gráfico que podría salir en una editorial de literatura infantil de autor (no kitsch)

Para libros de finanzas/negocios/autoayuda:
✓ Un diagrama funcional del siglo XIX con un elemento fuera de contexto que lo resignifica
✓ Un objeto de trabajo (balanza, gráfico, herramienta) con un detalle que contradice su uso

━━━ SOBRE LOS NOMBRES: deben sonar a DROP DE COLECCIÓN del libro específico ━━━
El nombre nace del cruzamiento de UN objeto Y UNA acción/estado concretos de ESTE libro —
nunca de la idea general del género. Test de paso: si le cambias el género al libro y el
nombre sigue quedando bien, es genérico — descártalo. 4 palabras máximo.
Regla de oro: usa sustantivos CONCRETOS y VISIBLES del material (objetos, animales, partes
del cuerpo, lugares, herramientas). PROHIBIDO usar sustantivos abstractos sueltos como
"verdad", "pregunta", "diálogo", "duda", "pasión", "memoria", "amistad", "umbral".

━━━ CÓMO CONSTRUIR CADA IDEA (regla de 3, NO hay ejemplos que copiar) ━━━
Cada idea = [OBJETO o ESCENA estrictamente del libro] + [DETALLE que resitúa su significado]
+ [TÉCNICA de ilustración que la vuelve pieza de colección]. Sin el detalle o la técnica,
es merch de aeropuerto — descártala y recomponla.
Si hay SEMILLAS S (abajo), úsalas LITERALMENTE: cada semilla ya es un cruce resuelto del
libro (ej. "personaje × objeto que no le pertenece"). Toma la semilla y decide SOLO la
ejecución (técnica, encuadre, paleta). No inventes un cruce distinto si la semilla ya lo da.
REGLA: cada idea DEBE referenciar la semilla o el fragmento del MATERIAL que la origina —
si no puedes citar de dónde sale, la idea es genérica y no vale.

{composition_directive}
{_v57_section}{brief_section}{_structured_constraints}{_paleta_constraint}{research_section}{_technical_guide}
{_angle_section}
MATERIAL DEL LIBRO (úsalo como fuente de energía, no como guión):
{json.dumps(analysis_dict, ensure_ascii=False, separators=(',', ':'))}{exclude_note}

{commercial_type_guide}

{_seeds_block}

GENERA EXACTAMENTE {n} IDEAS. Filtro de calidad antes de cada idea:
— ¿El nombre suena a drop de colección o suena a resumen escolar? → si es lo segundo, descártala
— ¿La imagen necesita texto explicativo para funcionar? → si sí, descártala
— ¿Podría salir en Highsnobiety o en un museo? → si no, descártala
— ¿Esta idea se parece COMPOSITIVAMENTE a otra que ya generaste en este lote? → si sí, cámbiala

OBLIGATORIO — DIVERSIDAD VISUAL REAL entre las {n} ideas (no solo nombres distintos):
Cada idea debe usar un ARQUETIPO COMPOSITIVO diferente. Distribuye entre los que apliquen
al tono real del libro — NO todos son pertinentes para todos los géneros:

  1. Objeto solo cargado de significado narrativo (sin figura humana, sin contexto)
  2. Composición técnica/diagrama/lámina — SOLO si el libro tiene ese registro (científico,
     filosófico, oscuro) — NO para libros luminosos/infantiles/románticos
  3. Retrato o rasgo físico de personaje — adaptado al tono (cálido para luminosos,
     perturbador solo para terror/oscuro, no como default universal)
  4. Tipografía como objeto gráfico — la frase/cita más representativa del libro
  5. Composición de dos elementos en relación (tensión si es oscuro, armonía si es luminoso,
     ironía si es satírico) — la relación que elige el tipo lo cambia todo
  6. Escena comprimida en 2-3 elementos que evocan el mundo del libro (con su tono real)
  7. Patrón, textura o elemento natural/botánico del libro con detalle narrativo escondido
     (apropiado para cualquier tono — la naturaleza puede ser oscura O luminosa)

Regla absoluta: si el libro es luminoso/familiar/esperanzador, NINGUNA idea puede usar
términos como "perturbador", "disidente", "anatómico alterado", "clínico", "macabro"
o cualquier registro que contradiga el tono real del material.
No repitas el mismo arquetipo en más de 2 ideas del lote completo.

SOBRE EL campo "composicion" — FÓRMULA OBLIGATORIA (prohibido ser vago):
Frases como "composición equilibrada", "elementos distribuidos armoniosamente"
o "diseño centrado y balanceado" son INACEPTABLES — no dicen nada accionable.
Usa esta fórmula exacta:
"[ELEMENTO PRINCIPAL] ocupa [%] del canvas, [posición: centrado/desplazado/diagonal/rotado Nº].
[ELEMENTO SECUNDARIO] ocupa [%] en [ubicación relativa al principal].
Jerarquía: se ve primero [X] a distancia, luego [Y], el detalle [Z] recompensa mirar de cerca.
Espacio negativo: [%] como [respiración/marco/tensión]."
Ejemplo de nivel exigido (sustituye A/B por LOS OBJETOS de TU libro — no copies):
"El objeto A ocupa 65% del canvas, centrado y rotado 8°. El elemento B brota desde
abajo-izquierda en 25% del espacio, envolviendo a A. 15% espacio negativo blanco."
El % y la posición dependen del objeto real de TU libro; usa cifras concretas.

SOBRE EL prompt_en — ESTRUCTURA OBLIGATORIA para Flux:
[SUJETO: qué objeto/figura exactamente, técnica de ilustración, colores específicos con hex si es posible]
[DETALLE PERTURBADOR: el elemento que no cuadra o que genera tensión — debe ser concreto y visual]
[COMPOSICIÓN: qué espacio ocupa cada cosa, relación espacial, jerarquía]
[TÉCNICA: crosshatch engraving / risograph grain / medical illustration ink / etc. — específico]
[SPECS: isolated graphic, pure white background, DTG print ready, high contrast, no background elements]
Mínimo 70 palabras. Flux necesita instrucciones visuales reales, no descripción de emociones.

RESPONDE SOLO con array JSON de exactamente {n} objetos (sin texto extra, sin markdown):
[
  {{
    "nombre": "máx 4 palabras — suena a drop de colección, no a título de ensayo",
    "angulo": "UNA de las 8 etiquetas de brain-v2 (de la lista de arriba) — la que rige ESTA idea",
    "tension": "1 frase: por qué sorprende o completa esta idea",
    "angulo_detail": "1 línea: cómo se aplica el ángulo al objeto o especificidad de ESTE libro",
    "tipo": "categoría creativa ESPECÍFICA al tono de ESTE libro (2-4 palabras). NO uses estas etiquetas genéricas: 'objeto cargado', 'artefacto disidente', 'lámina anatómica perturbadora' a menos que el libro realmente lo justifique. Inventa la etiqueta que mejor describe EL TIPO VISUAL de ESTA idea: 'botánica narrativa', 'mapa fragmentado', 'retrato entrañable', 'gráfico de tensión', etc.",
    "descripcion": "2 oraciones: QUÉ se ve exactamente (objeto, técnica, detalle) + POR QUÉ genera tensión",
    "elemento_central": "el gráfico principal — objeto o figura con técnica e ilustración concretas",
    "composicion": "[ELEMENTO PRINCIPAL] ocupa [%]% del canvas en [posición]. [SECUNDARIO] ocupa [%]% en [ubicación relativa]. Jerarquía: [qué se ve primero/segundo/detalle]. Espacio negativo [%]% como [función]",
    "fuente_narrativa": "qué del libro lo originó — escena, objeto, frase o personaje ESPECÍFICO del material",
    "paleta": ["#hex1","#hex2","#hex3","#hex4"],
    "prompt_en": "[SUJETO concreto con técnica] [DETALLE que genera tensión] [COMPOSICIÓN espacial] [TÉCNICA de ilustración] isolated graphic composition, pure white background, DTG print ready, high contrast",
    "negative_prompt": "background scene, environment, person wearing shirt, model, photograph, simple clipart, generic symbol floating alone, inspirational poster style, decorative flowers, stars background, gradient sky, text overlay, motivational quote, hooded figure, cloaked silhouette, person standing facing full moon, robed figure back view, generic human silhouette against circular light, cape silhouette, mysterious figure with hood from behind, lone figure standing before glowing orb, artist signature, cursive signature, monogram, autograph, hand-signed text, scribbled name in corner"
  }}
]"""

            # v59: voz creativa según el tono REAL del libro (calculado en analyze_book
            # a partir de la lectura completa) — antes se usaba siempre la misma voz
            # oscura/filosófica sin importar el contenido del libro.
            # FASE 0: brief.mood sobreescribe el tono objetivo del system prompt.
            _creative_tono = _brief_tono or (getattr(analysis, "tono_dominante", "") or "neutral")
            _creative_system = build_creative_system(_creative_tono)

            # Lote 1: primeras 8 ideas (o n_ideas si el brief pide menos)
            # num_ctx ampliado a 12288 cuando hay semillas narrativas — el prompt crece ~1500 tokens
            # v59: ventana ampliada — los topes de analysis_dict subieron (más
            # personajes/situaciones/frases gracias a la lectura multi-fragmento),
            # así que el prompt de entrada es más largo que antes.
            _ctx_window = 14336 if _seeds_block else 10240
            if _proposer_model:  # FASE 2: 7B no entra con 14336 en la RTX 6GB — cápalo
                _ctx_window = min(_ctx_window, 8192)
            _lote1_n    = min(8, _brief_n_target)  # FASE 0: n_ideas cap del brief
            items_1 = await self._validator.call_with_validation(
                prompt        = _build_idea_prompt(_lote1_n),
                expected_type = list,
                max_tokens    = max(4200, _lote1_n * 650),
                max_retries   = 3,
                retry_suffix  = f"\n\nIMPORTANTE: Responde ÚNICAMENTE con el array JSON de {_lote1_n} objetos, sin cortar.",
                num_ctx       = _ctx_window,
                temperature   = 0.97,  # v45: temperatura alta para máxima creatividad — el validator reintenta si el JSON falla
                system        = _creative_system,
                model         = _proposer_model,
            )
            if not isinstance(items_1, list):
                items_1 = []
            L.info(f"Lote 1: {len(items_1)} ideas obtenidas")

            # Lote 2: las restantes del objetivo, excluyendo las ya generadas
            nombres_1   = [i.get("nombre", "") for i in items_1 if isinstance(i, dict)]
            needed      = _brief_n_target - len(items_1)
            items_2: list = []
            if needed > 0:
                try:
                    items_2 = await self._validator.call_with_validation(
                        prompt        = _build_idea_prompt(needed, exclude_nombres=nombres_1),
                        expected_type = list,
                        max_tokens    = max(2800, needed * 600),
                        max_retries   = 2,
                        retry_suffix  = f"\n\nIMPORTANTE: Responde ÚNICAMENTE con el array JSON de {needed} objetos, sin cortar.",
                        num_ctx       = _ctx_window,
                        temperature   = 0.85,  # FIX BUG-NEW-10: alta temp para creatividad
                        system        = _creative_system,
                        model         = _proposer_model,
                    )
                    if not isinstance(items_2, list):
                        items_2 = []
                    L.info(f"Lote 2: {len(items_2)} ideas obtenidas")
                except Exception as e2:
                    L.warn(f"Lote 2 falló ({e2}) — continuando con lote 1 solamente")

            items = items_1 + items_2
            # v60: dedup determinista post-parse — el LLM recicla nombres o el mismo
            # elemento_central entre lotes pese al exclude_note. Aquí en Python
            # dropeamos dups sin depender del modelo.
            _raw_count = len(items)
            L.debug(f"DEDUP-MARKER debug, raw={_raw_count}")
            items = _dedupe_ideas(items, _brief_n_target)
            L.info(f"Total ideas crudas: {_raw_count} → {len(items)} tras dedup")
        with L.step("proposer_v2"):
            if not isinstance(items, list):
                L.warn(f"Ideas parse: respuesta no es lista — tipo={type(items).__name__}")
                return []

            # FASE 2 proposer v2 (brain-v2 §3.2 + §3.1c): el ángulo es obligatorio
            # y validado. Parseo → best-of-K por slot con diversidad → fallback
            # SIN_ANGULO. La selección (heteroagencia) vive en core/use_cases/
            # proposer_v2.py (puro, espejado backend ↔ orchestrator).
            corpus = _build_parroting_corpus(_genero_val)
            criticados = [parse_candidate(i) for i in items if isinstance(i, dict)]
            rotated = rotacion_angulos(_brief_n_target, _brief_angulos or None)
            L.info(
                f"Proposer v2: {len(criticados)} ideas crudas parseadas — "
                f"corpus parroting={len(corpus)}, slots={_brief_n_target}, "
                f"rotación=`{rotated[0] if rotated else '—'}…`"
            )

            # Genera 1 idea extra para un slot, con el ángulo objetivo forzado en
            # el prompt (consigna específica) y excluyendo lo ya aceptado.
            async def _propose_extra(slot_index: int, target_angle: str, nombres_vistos: list[str]):
                try:
                    dirs = _angle_directives_section([target_angle]) if target_angle else ""
                    raw = await self._validator.call_with_validation(
                        prompt        = _build_idea_prompt(1, exclude_nombres=nombres_vistos, angle_directives=dirs),
                        expected_type = list,
                        max_tokens    = 1600,
                        max_retries   = 1,
                        retry_suffix  = "\n\nIMPORTANTE: Responde ÚNICAMENTE con el array JSON de 1 objeto.",
                        num_ctx       = _ctx_window,
                        temperature   = 0.97,
                        system        = _creative_system,
                        model         = _proposer_model,
                    )
                    if isinstance(raw, list) and raw and isinstance(raw[0], dict):
                        return parse_candidate(raw[0])
                    return None
                except Exception as e_slot:
                    L.warn(f"Proposer v2: generación extra del slot {slot_index} falló (no crítico): {e_slot}")
                    return None

            accepted: list[DesignIdea] = []
            batch_angulos: list[str] = []
            total_retries = 0

            for slot in range(_brief_n_target):
                base = criticados[slot] if slot < len(criticados) else None
                target_angle = rotated[slot] if slot < len(rotated) else ""
                nombres_vistos = [a.nombre for a in accepted if a.nombre]
                candidatos: list[DesignIdea] = []
                intentos = 1 if base is not None else 0
                if base is not None:
                    candidatos.append(base)

                # Best-of-K: hasta BEST_OF_K_ATTEMPTS candidatos evaluados por
                # slot; si no aparecen candidatos válidos, se re-muestrea hasta
                # MAX_SLOT_RETRIES (8) reintentos. Nunca se aborta el job.
                while intentos < MAX_SLOT_RETRIES and len(candidatos) < BEST_OF_K_ATTEMPTS:
                    extra = await _propose_extra(slot, target_angle, nombres_vistos)
                    intentos += 1
                    if extra is not None:
                        candidatos.append(extra)
                        if extra.nombre and extra.nombre not in nombres_vistos:
                            nombres_vistos.append(extra.nombre)

                elegido = refine_slot(candidatos, corpus, batch_angulos, _brief_angulos or None)
                if elegido is None:
                    L.warn(f"Proposer v2: slot {slot} sin candidatos generados — se omite")
                    continue
                # Normaliza etiquetas no canónicas (o el fallback SIN_ANGULO).
                elegido.angulo = canonical_angulo(elegido.angulo) or SIN_ANGULO
                accepted.append(elegido)
                if elegido.angulo != SIN_ANGULO:
                    batch_angulos.append(elegido.angulo)
                total_retries += max(0, intentos - 1)
                L.debug(f"Proposer v2: slot {slot} → '{elegido.nombre}' ángulo={elegido.angulo} (intentos={intentos})")

            ideas = accepted
            sin_n = sum(1 for i in ideas if i.angulo == SIN_ANGULO)
            L.info(
                f"Proposer v2: lote final {len(ideas)} ideas — SIN_ANGULO={sin_n} "
                f"({(100.0 * sin_n / len(ideas)) if ideas else 0.0:.0f}%), "
                f"reintentos_extra={total_retries}, ángulos={[i.angulo for i in ideas]}"
            )
            L.ok(f"{len(ideas)} ideas generadas — tipos: {list({i.tipo for i in ideas})}")
        return ideas

    async def generate_variations(
        self,
        source_idea: "DesignIdea",
        n: int = 3,
        genero: str = "",
        mood: str = "",
        tono_dominante: str = "",
    ) -> list["DesignIdea"]:
        """
        v58.2: Genera N variaciones de UNA idea ya elegida.
        El concepto narrativo (fuente_narrativa) se mantiene — lo que cambia
        es la EJECUCIÓN visual: técnica de ilustración, encuadre, paleta,
        nivel de abstracción. Cada variación debe sentirse como una alternativa
        real que un director de arte pondría sobre la mesa, no un sinónimo.

        Casos de uso típicos:
          - "Me gusta el concepto pero quiero ver otras formas de dibujarlo"
          - "Quiero la misma idea pero más minimalista / más detallada / con otra paleta"
        """
        L = _get_logger()

        system_prompt = (
            "Eres el director creativo de MADWAYS. El cliente eligió UN concepto "
            "y quiere ver variaciones reales de cómo ejecutarlo visualmente — "
            "no la misma idea repetida con sinónimos, sino alternativas genuinas "
            "que un director de arte pondría sobre la mesa."
        )

        prompt = f"""{system_prompt}

IDEA BASE A VARIAR:
  Nombre: {source_idea.nombre}
  Tipo: {source_idea.tipo}
  Descripción: {source_idea.descripcion}
  Elemento central: {source_idea.elemento_central}
  Composición: {source_idea.composicion}
  Fuente narrativa: {source_idea.fuente_narrativa}
  Paleta actual: {", ".join(source_idea.paleta)}

CONTEXTO: género={genero}, mood={mood}

GENERA EXACTAMENTE {n} VARIACIONES de esta idea. La fuente_narrativa (qué del libro
la originó) se MANTIENE igual en todas — es el mismo concepto. Lo que debe cambiar
en cada variación es la EJECUCIÓN:

  Eje 1 — TÉCNICA: cambia entre etching/grabado, risograph, linocut, stippling,
          medical illustration, ink wash, screen print halftone, vector geométrico
  Eje 2 — ENCUADRE: cambia el ángulo, el zoom, qué parte del elemento central
          se enfatiza, si es de cerca o composición amplia
  Eje 3 — NIVEL DE ABSTRACCIÓN: una variación más literal/figurativa,
          otra más simbólica/reducida, otra más detallada/maximalista
  Eje 4 — PALETA: cada variación puede usar una paleta distinta dentro del
          mismo universo tonal del libro (no cambies a colores random)

Cada variación debe tener su PROPIO nombre (no "Variación 1", sino un nombre real
de drop), su propio prompt_en completo (80+ palabras, prosa narrativa, técnica
específica), y debe sentirse como una pieza distinta aunque el concepto sea el mismo.

PROHIBIDO: cambiar solo el color y llamarlo variación. Cambiar solo una palabra
del prompt. Que las {n} variaciones se vean intercambiables entre sí.

Responde SOLO con array JSON de {n} objetos, mismo formato que una idea normal:
[{{
  "nombre": "nombre de drop distinto al original",
  "tipo": "{source_idea.tipo}",
  "descripcion": "qué cambia respecto al original y por qué",
  "elemento_central": "el mismo concepto, ejecutado distinto",
  "composicion": "encuadre y proporciones de ESTA variación",
  "fuente_narrativa": "{source_idea.fuente_narrativa}",
  "paleta": ["#hex1","#hex2","#hex3"],
  "prompt_en": "prosa narrativa 80+ palabras con técnica específica distinta a las otras variaciones, composición espacial, isolated graphic composition, pure white background, DTG print ready, high contrast, no text no letters",
  "negative_prompt": "text, letters, background scene, hooded figure facing moon, man in suit silhouette, generic symbol floating, stock vector, corporate graphic, watermark, gradient background, artist signature, cursive signature, monogram"
}}]"""

        raw = await self._chat(prompt, max_tokens=4096, num_ctx=4096, temperature=0.95,
                                system=build_creative_system(tono_dominante or "neutral"))
        try:
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.lstrip("`").lstrip("json").strip()
                cleaned = cleaned.rstrip("`").strip()
            items = json.loads(cleaned)
            if not isinstance(items, list):
                items = [items]
        except Exception as e:
            L.warn(f"generate_variations: JSON inválido — {e}")
            return []

        variations = [
            DesignIdea(
                nombre           = str(i.get("nombre", f"{source_idea.nombre} (variante)")),
                tipo             = str(i.get("tipo", source_idea.tipo)),
                descripcion      = str(i.get("descripcion", "")),
                elemento_central = str(i.get("elemento_central", "")),
                paleta           = i.get("paleta", source_idea.paleta) if isinstance(i.get("paleta"), list) else source_idea.paleta,
                prompt_en        = " ".join(i["prompt_en"]) if isinstance(i.get("prompt_en"), list)
                                   else str(i.get("prompt_en") or ""),
                negative_prompt  = " ".join(i["negative_prompt"]) if isinstance(i.get("negative_prompt"), list)
                                   else str(i.get("negative_prompt") or ""),
                fuente_narrativa = str(i.get("fuente_narrativa", source_idea.fuente_narrativa)),
                composicion      = str(i.get("composicion", "")),
            )
            for i in items
            if isinstance(i, dict)
        ]
        # v60: dedup de nombres entre variaciones — el modelo repite nombres de
        # variaciones aunque cada una pide nombre propio.
        seen_names: set[str] = set()
        variations_ok: list = []
        for _v in variations:
            _name = (_v.nombre or "").strip().lower()
            if _name and _name in seen_names:
                continue
            seen_names.add(_name)
            variations_ok.append(_v)
        variations = variations_ok
        L.info(f"generate_variations: {len(variations)} variaciones generadas de '{source_idea.nombre}'")
        return variations

    async def refine_prompt(self, idea: "DesignIdea", garment: str, style: str,
                          learned_style: dict | None = None,
                          blueprint_context: str | None = None,
                          flux_tech_section: str | None = None,
                          tono_dominante: str = "",
                          technical_section: str | None = None) -> dict:
        # v58: flux_tech_section = resultados de búsqueda en internet sobre técnicas
        # de ilustración y prompting para Flux — se inyecta en el prompt del LLM.
        L = _get_logger()
        L.phase("REFINE_PROMPT — Ollama")
        idea_dict = {
            "nombre": idea.nombre, "tipo": idea.tipo,
            "descripcion": idea.descripcion, "prompt_en": idea.prompt_en,
            "negative_prompt": idea.negative_prompt,
            "elemento_central": idea.elemento_central,  # FIX BUG-NEW-11: incluir elemento_central
            "paleta": idea.paleta,                       # FIX BUG-NEW-11: incluir paleta
        }
        style_guides = {
            "lineart": "clean black line art on transparent background, bold outlines, no gradients, screen-print ready",
            "vintage": "vintage distressed graphic, aged texture, retro color palette, faded worn look, classic americana",
            "minimal": "minimalist design, flat colors, strong negative space, bold simple shapes, modern clean",
            "gothic":  "dark gothic illustration, intricate details, skulls roses thorns, dramatic high contrast, metal aesthetic",
            "psychedelic": "psychedelic surrealist art, vivid neon colors, warped perspective, trippy patterns, 70s poster art",
            "botanical":   "detailed botanical illustration, fine line engraving style, nature elements, earthy tones",
            "brutalist":   "brutalist graphic design, raw typography, harsh contrast, industrial aesthetic, bold blocks",
        }
        garment_notes = {
            "tshirt": "centered chest print, 30x30cm area",
            "hoodie": "centered chest or full back print",
            "totebag": "centered square print",
            "cap": "small embroidered front panel design",
            "poster": "full poster layout with margins",
            "longsleeve": "chest print or sleeve wrap",
        }

        # ── Selección inteligente del modelo según tipo de diseño ─────────
        # Mapea el tipo de idea al modelo de Flux más adecuado
        FLUX_MODEL_SELECTOR = {
            "Personaje Mutado":      {"model_hint": "flux-realism", "note": "prefer photorealistic surrealism, hyper-detailed character transformation"},
            "Escena Imposible":      {"model_hint": "flux-art",     "note": "painterly, dreamlike composition with impossible physics"},
            "Símbolo Conspiranoico": {"model_hint": "flux-graphic", "note": "bold graphic design, icon-like, flat vector with hidden details"},
            "Tipografía Delirante":  {"model_hint": "flux-graphic", "note": "typography-driven, architectural letterforms, biomechanical text"},
            "Patrón Perturbador":    {"model_hint": "flux-pattern", "note": "seamless-style repeat, detailed, slightly uncanny elements"},
            "Surrealismo Narrativo": {"model_hint": "flux-art",     "note": "surrealist oil painting meets digital, Dalí-esque dreamscape"},
            "Collage Anacrónico":    {"model_hint": "flux-art",     "note": "mixed-media collage, cut-paper texture, layered epochs"},
            "Horror Cómico":         {"model_hint": "flux-art",     "note": "cartoon horror, exaggerated proportions, dark humor illustration"},
            "Tendencia Mutante":     {"model_hint": "flux-graphic", "note": "trend-aware: Y2K, hyperpop, maximalist — bold and commercial"},
            # Tipos legacy
            "Personaje":  {"model_hint": "flux-realism", "note": "detailed character portrait"},
            "Escena":     {"model_hint": "flux-art",     "note": "narrative scene illustration"},
            "Símbolo":    {"model_hint": "flux-graphic", "note": "icon / symbol design"},
            "Tipografía": {"model_hint": "flux-graphic", "note": "typography composition"},
            "Patrón":     {"model_hint": "flux-pattern", "note": "repeat pattern design"},
            "Abstracto":  {"model_hint": "flux-art",     "note": "abstract expressive composition"},
            "Collage":    {"model_hint": "flux-art",     "note": "collage mixed media"},
            "Retrato Oscuro": {"model_hint": "flux-realism", "note": "dark dramatic portrait"},
            "Tendencia":  {"model_hint": "flux-graphic", "note": "trend-driven graphic"},
        }
        model_info = FLUX_MODEL_SELECTOR.get(idea.tipo, {"model_hint": "flux-art", "note": "versatile artistic composition"})
        model_hint = model_info["model_hint"]
        model_note = model_info["note"]

        style_note   = style_guides.get(style, style)
        garment_note = garment_notes.get(garment, garment)

        # ── Construir sección del estilo aprendido si existe ──────────────
        learned_section = ""
        if learned_style:
            ls_mod         = learned_style.get("prompt_modifier", "")
            ls_neg         = learned_style.get("negative_modifier", "")
            ls_desc        = learned_style.get("description", "")
            ls_colors      = ", ".join(learned_style.get("key_colors", []))
            ls_name        = learned_style.get("name", "estilo de referencia")
            # v47: campos de composición espacial
            ls_layout      = learned_style.get("composition_layout", "")
            ls_text        = learned_style.get("text_treatment", "")
            ls_hierarchy   = learned_style.get("visual_hierarchy", "")
            ls_proportions = learned_style.get("spatial_proportions", "")

            # Bloque de composición — solo si hay datos capturados
            composition_block = ""
            comp_parts = []
            if ls_layout:      comp_parts.append(f"- Distribución del espacio: {ls_layout}")
            if ls_hierarchy:   comp_parts.append(f"- Jerarquía visual (1º→2º→detalle): {ls_hierarchy}")
            if ls_proportions: comp_parts.append(f"- Proporciones: {ls_proportions}")
            if ls_text:        comp_parts.append(f"- Tipografía: {ls_text}")
            if comp_parts:
                composition_block = (
                    "\n\nCOMPOSICIÓN DE REFERENCIA (replica esta estructura espacial):\n"
                    + "\n".join(comp_parts)
                    + "\n→ Especifica en el prompt dónde va cada elemento y qué % del espacio ocupa."
                )

            learned_section = (
                f"\n\nESTILO GRÁFICO DE REFERENCIA (obligatorio — define LOOK y COMPOSICIÓN):"
                f"\n- Nombre: {ls_name}"
                f"\n- Arte gráfico: {ls_desc}"
                f"\n- Palabras clave técnicas: {ls_mod}"
                f"\n- Colores: {ls_colors}"
                f"\n- Excluir: {ls_neg}"
                f"{composition_block}"
                f"\n\nINSTRUCCIÓN: Aplica AMBAS cosas del estilo de referencia:"
                f"\n1. TÉCNICA: {ls_mod} — cómo se dibuja"
                f"\n2. COMPOSICIÓN: cómo se divide el espacio y qué ocupa más área"
                f"\nFórmula: [elemento del libro] + [técnica] + [composición de referencia]"
            )

        # ── Sección de blueprint literario si existe ─────────────────────
        blueprint_section = ""
        if blueprint_context:
            blueprint_section = (
                f"\n\nBLUEPRINT DE DISEÑO v57 — aplicar TODAS las directivas al arte:\n"
                f"{blueprint_context}\n"
                f"→ La zona de impresión, tipografía, color de tela y sistema díptico son OBLIGATORIOS.\n"
                f"→ Ignorarlos produce un prompt genérico, no un prompt MADWAYS.\n"
            )

        # ── Cerebro técnico v1: restricciones reales de producción ──────
        technical_section_block = ""
        if technical_section:
            technical_section_block = (
                f"\n\nDIRECTIVA TÉCNICA DE PRODUCCIÓN (obligatorio respetarla):\n"
                f"{technical_section}\n"
                f"→ Describe el artwork respetando estas reglas: cobertura de tinta dentro "
                f"de límites, sin exigir registros de impresión imposibles, contraste "
                f"suficiente sobre el color de la tela, y tipografía (si aparece) legible "
                f"al tamaño mínimo. Si la idea contradice una regla, ajusta la descripción "
                f"para que sea producible — no la des por buena sin adaptarla."
            )

        with L.step("llm_refine_prompt"):
            L.info(f"Refinando prompt — idea='{idea.nombre}'  tipo={idea.tipo}  "
                   f"garment={garment}  style={style}  model_hint={model_hint}")
            result = await self._validator.call_with_validation(
                prompt = (
                    # FIX v58: prompt mejorado con estructura narrativa (Flux responde mejor
                    # a prosa descriptiva que a listas de keywords) + principios de composición
                    # profesionales: golden ratio, tensión visual, técnica específica de ilustración.
                    f"Eres el especialista de producción de MADWAYS — merch literario LIVE DIFFERENT.\n\n"
                    f"MISIÓN: Escribir el prompt de Flux más preciso posible para este artwork.\n"
                    f"Flux genera mejores resultados con prosa narrativa descriptiva que con keywords.\n"
                    f"Escribe como si describieras la imagen a un ilustrador senior.\n\n"
                    # FIX EJ-6 (refine degradaba ideas buenas): el prompt_en del JSON ES
                    # el sujeto real de la idea (objeto/personaje/escena del libro + técnica).
                    # El modelo 3b tendía a sustituirlo por clichés genéricos ("hombre de traje
                    # con capa...") y a mezclar idiomas. Directiva de fidelidad + idioma.
                    f"FIDELIDAD AL PROMPT ORIGINAL (regla nº1, sobre todo lo demás):\n"
                    f"El campo prompt_en del JSON es el SUJETO real de la idea — conserva sus "
                    f"sustantivos centrales (objeto/personaje/escena y técnica) tal cual. Ej.: si la "
                    f"idea es un 'mapa fragmentado', el prompt describe el mapa, NUNCA un 'hombre de "
                    f"traje', una 'persona con capa' ni ninguna figura genérica. Prohibido sustituir "
                    f"el sujeto por un cliché (extraño con capa, silueta ante la luna, escena de "
                    f"propaganda). Tu trabajo es EXPANDIR ese sujeto con técnica de ilustración, "
                    f"composición con % y specs de impresión, no inventar uno distinto.\n"
                    f"IDIOMA: los sustantivos del sujeto se mantienen en el idioma del prompt_en "
                    f"(suele ser español); los términos técnicos de ilustración/impresión van en "
                    f"inglés. NO traduzcas el sujeto a otro idioma ni lo reescribas con otras palabras.\n\n"
                    f"IDEA A PRODUCIR:\n{json.dumps(idea_dict, ensure_ascii=False)}\n\n"
                    f"PRENDA: {garment} ({garment_note})\n"
                    f"ESTILO: {style} — {style_note}\n"
                    f"TIPO DE GRÁFICO ({idea.tipo}): {model_note}\n"
                    f"{learned_section}{blueprint_section}{technical_section_block}"
                    # v58: técnicas de Flux investigadas en tiempo real
                    + (f"\n{flux_tech_section}\n" if flux_tech_section else "\n")
                    # v58 / v58.6: few-shots de Gemini Teacher + Self Teacher combinados
                    + _get_combined_refine_few_shots(idea.tipo, getattr(idea, "genero", ""))
                    + "━━━ PRINCIPIOS DE COMPOSICIÓN PROFESIONAL (aplica todos) ━━━\n"
                    "1. JERARQUÍA VISUAL (Golden Ratio): elemento principal 60-70% del canvas.\n"
                    "   El ojo lo ve primero. Secundarios ocupan 20-25%. 10-15% espacio negativo activo.\n"
                    "2. TENSIÓN A DOS DISTANCIAS: a 3 metros una imagen poderosa y clara.\n"
                    "   A 30 cm detalles que rewarden — texturas, irregularidades, capas ocultas.\n"
                    "3. TÉCNICA ESPECÍFICA: nombra la técnica exacta. No 'illustration style' genérico.\n"
                    f"   Usa técnicas como: {_technique_suggestions_for(tono_dominante)}, etc. "
                    "(elige la que mejor sirva a ESTA idea, no listes todas).\n"
                    "4. PALETA CONTROLADA: máx 3 colores. Cita hex cuando la idea los especifica.\n"
                    "5. REFERENCIA DE CALIDAD: nivel de Shepard Fairey (icónico), Aaron Horkey\n"
                    "   (detalle técnico), Albrecht Dürer (grabado preciso), o Saul Bass (reducción).\n"
                    "   Nunca clipart, nunca stock vector, nunca motivational poster.\n\n"
                    "━━━ ESTRUCTURA DEL PROMPT (una sola descripción fluida, no lista) ━━━\n"
                    "  QUÉ: sujeto exacto, características físicas concretas, colores hex\n"
                    "  CÓMO: técnica de ilustración específica, acabado, nivel de detalle\n"
                    "  DÓNDE: composición espacial — % del canvas, relación entre elementos\n"
                    "  TENSIÓN: el elemento inesperado que genera interés visual\n"
                    "  SPECS: isolated graphic composition, pure white background, DTG print ready\n\n"
                    "PROHIBICIONES ABSOLUTAS:\n"
                    "- CERO texto/letras/palabras — el sistema añade tipografía por separado\n"
                    "- Sin fondos decorativos, gradientes ni escenas ambientadas\n"
                    "- Sin siluetas genéricas (hombre de traje, rayos de sol propaganda)\n"
                    "- Sin iconos flotantes sobre negro — el fondo SIEMPRE es blanco\n"
                    "- Sin clipart ni stock vector — arte de autor siempre\n"
                    "- CERO firmas de artista, monogramas, garabatos cursivos en una esquina —\n"
                    "  Flux tiende a añadir 'firma de autor' como detalle falso de autenticidad. PROHIBIDO.\n\n"
                    "Responde SOLO con JSON válido (sin markdown, sin texto extra):\n"
                    '{"prompt": "[prosa narrativa descriptiva mínimo 80 palabras: QUÉ se ve exactamente, CÓMO está ilustrado con técnica específica, DÓNDE están los elementos en el canvas con proporciones, QUÉ tensión visual tiene el detalle que no cuadra] isolated graphic composition, pure white background, DTG print ready, high contrast, no text no letters no words no numbers",'
                    '"negative_prompt": "text, letters, words, typography, numbers, alphabet, script, handwriting, calligraphy, watermark, caption, label, background scene, environment, landscape, person wearing shirt, model, photograph, '
                    'realistic setting, complex background, colored background, gradient background, ambient lighting, '
                    'decorative stars, inspirational poster style, generic floating symbol, clip art, kitsch, '
                    + _negative_prompt_warm_ban(tono_dominante) +
                    'man in suit silhouette, businessman pointing finger, radial sunburst rays background, '
                    'propaganda poster silhouette, obey-style generic graphic, anonymous suited figure, '
                    'generic human silhouette with sunrays, stock vector businessman, corporate motivational poster, '
                    'hooded figure facing moon, cloaked silhouette back view, robed mysterious figure, '
                    'person standing before full moon, lone figure against circular glow, cape silhouette, '
                    'generic hooded character, dark fantasy stock silhouette, figure with hood from behind, '
                    'artist signature, cursive signature in corner, monogram, autograph, hand-signed name, '
                    'scribbled artist name, fake authenticity mark, painter signature bottom right",'
                    '"model_recommendation":"' + model_hint + '","style_applied":"' + style + '"}'
                ),
                expected_type = dict,
                max_tokens    = 700,
                max_retries   = 2,
                system        = build_creative_system(tono_dominante or "neutral"),
            )

        with L.step("parse_refined_prompt"):
            refined_prompt = result.get("prompt", idea.prompt_en)
            refined_neg    = result.get("negative_prompt", idea.negative_prompt or "blurry, low quality, busy background, watermark, artist signature, cursive signature, monogram")
            # FIX: coercionar a str por si el LLM devuelve lista
            if isinstance(refined_prompt, list): refined_prompt = " ".join(refined_prompt)
            if isinstance(refined_neg,    list): refined_neg    = " ".join(refined_neg)
            model_rec      = result.get("model_recommendation", model_hint)
            L.ok(f"Prompt refinado: {len(refined_prompt)} chars — modelo recomendado: {model_rec}")
            L.debug(f"Prompt final: {refined_prompt[:200]}...")

        return {"prompt": refined_prompt, "negative_prompt": refined_neg,
                "model_recommendation": model_rec}

    async def plan_complements(
        self, render_image: bytes, garment: str, style: str,
        analysis: Optional["BookAnalysis"] = None,
        idea: Optional["DesignIdea"] = None,
        diptych_hint: str = "", typography_hint: str = "",
    ) -> ComplementPlan:
        """
        Paso 2 del pipeline de complementos (post-generación):
          1. llava describe el render central ya generado (color, elementos,
             estilo, qué elemento podría aislarse como motivo simple)
          2. El LLM de texto decide wordmark, sello, copy opcional y
             estrategia del frente, usando esa descripción + contexto del
             libro/blueprint como insumo.
        El wordmark/sello se renderizan después con fuentes reales via
        LayerCompositor — acá solo se decide el CONTENIDO, nunca se le pide
        a Flux que "imagine" texto (es conocido que sale ilegible).
        """
        L = _get_logger()
        cfg = await self._get_cfg()
        vision_model = os.getenv("OLLAMA_VISION_MODEL", "llava:7b")

        with L.step("vision_describe_render"):
            img_b64 = base64.b64encode(render_image).decode()
            headers = {"Content-Type": "application/json"}
            if cfg.token:
                headers["Authorization"] = f"Bearer {cfg.token}"
            try:
                async with httpx.AsyncClient(timeout=120.0) as c:
                    resp = await c.post(
                        f"{cfg.url}/api/generate",
                        headers=headers,
                        json={
                            "model": vision_model,
                            "prompt": (
                                f"Analyze this graphic design artwork, intended to be printed on a "
                                f"{garment} ({style} style). Answer specifically:\n"
                                "1) MAIN ELEMENTS: what subjects/objects/motifs appear\n"
                                "2) COLOR PALETTE: approximate hex codes of the dominant colors\n"
                                "3) ART STYLE: illustration technique used\n"
                                "4) ISOLATABLE MOTIF: which single element (if any) could stand alone as "
                                "a simplified companion graphic, separate from the rest\n"
                                "Be specific and technical, like briefing another designer."
                            ),
                            "images": [img_b64],
                            "stream": False,
                        },
                    )
                    resp.raise_for_status()
                    render_description = resp.json().get("response", "").strip()
                L.ok(f"Render descrito por visión ({vision_model}): {len(render_description)} chars")
            except Exception as e:
                L.warn(f"vision_describe_render falló ({type(e).__name__}: {e}) — sigo sin descripción")
                render_description = ""

        idea_dict = idea.to_dict() if idea and hasattr(idea, "to_dict") else {}
        context_block = ""
        if diptych_hint:
            context_block += f"\nSISTEMA NARRATIVO FRENTE+ESPALDA (del blueprint):\n{diptych_hint}\n"
        if typography_hint:
            context_block += f"\nDIRECTIVA TIPOGRÁFICA (del blueprint):\n{typography_hint}\n"
        if idea_dict:
            context_block += f"\nCONTEXTO DE LA IDEA:\n{json.dumps(idea_dict, ensure_ascii=False)}\n"

        with L.step("plan_complements_decision"):
            result = await self._validator.call_with_validation(
                prompt=(
                    f"Eres el director de arte de MADWAYS. Ya se generó el diseño central para un "
                    f"{garment} estilo {style}. Tu trabajo es decidir los COMPLEMENTOS que acompañan "
                    f"ese diseño — no el diseño en sí.\n\n"
                    f"DESCRIPCIÓN DEL RENDER CENTRAL (analizado por visión):\n"
                    f"{render_description or '(sin descripción disponible)'}\n"
                    f"{context_block}\n"
                    "Decidí:\n"
                    "1. WORDMARK: texto corto temático (NO necesariamente el título literal del libro — "
                    "algo evocador y corto, como una marca), tratamiento tipográfico coherente con el "
                    "estilo del render ('clean', 'graffiti_drip', 'embroidery' o 'brush').\n"
                    "2. SELLO: texto muy corto (2-5 palabras), tipo 'stamp' (recuadro/sello) o 'label' "
                    "(etiqueta de texto plano) — una firma consistente de la pieza.\n"
                    "3. COPY EDITORIAL: 2-3 frases temáticas cortas para el reverso, o null si el diseño "
                    "es mejor sin texto adicional (diseños minimalistas no lo necesitan).\n"
                    "4. FRENTE: cómo resolver un motivo simplificado para el frente de la prenda — "
                    "'crop' (recorte/zoom de la misma imagen ya generada — da una pista concreta de qué "
                    "encuadrar), 'generate' (nuevo prompt para Flux de un motivo relacionado, mismo estilo "
                    "y paleta — da el prompt), o 'none' (sin diseño de frente, demasiado simple para dividir).\n"
                    "5. GRAPHIC_ELEMENTS: entre 8 y 12 elementos gráficos ADICIONALES que se dibujan y "
                    "se compondrán sobre la prenda. Una camiseta real lleva quince cosas a la vez, no dos: "
                    "medido sobre la referencia de producto, el conjunto es wordmark + lema + subtítulo + "
                    "número de season + sello + copy + arte central + apliques + cadenas + strass + "
                    "detalles metálicos + etiqueta. Cada elemento describe QUÉ dibujar en una frase, con "
                    "el estilo y la paleta del render central. Elige 'role' entre: badge (emblema "
                    "compacto), motif (motivo secundario), border (filete que rodea el conjunto), corner "
                    "(ornamento de esquina), applique (parche bordado: mariposa, estrella, escudo), "
                    "hardware (cadena, anilla, remache — el metal de la prenda), label (etiqueta tejida o "
                    "marca de garantía), number (numeral grande), ribbon (cinta diagonal con el lema) y "
                    "splatter (salpicadura de tinta). Los roles number, ribbon y label llevan su texto en "
                    "el campo 'text'; los demás no lo necesitan. 'side': front, back o both. "
                    "No uses [] salvo que el diseño sea literalmente un cuadro vacío: si te quedás corto, "
                    "el sistema completa con su inventario, pero lo que vos elijas manda.\n\n"
                    "Responde SOLO con JSON válido (sin markdown, sin texto extra):\n"
                    '{"dominant_palette": ["#hex1", "#hex2"], '
                    '"wordmark": {"text": "...", "subtext": "...", "style_treatment": "clean", '
                    '"include_on_front_mini": true}, '
                    '"seal": {"text": "...", "style": "stamp"}, '
                    '"body_copy": null, '
                    '"front_design": {"strategy": "crop", "crop_hint": "...", "generate_hint": null}, '
                    '"graphic_elements": [{"prompt": "...", "role": "badge", "side": "back", '
                    '"scale": 0.2, "text": ""}, {"prompt": "...", "role": "ribbon", '
                    '"side": "back", "scale": 0.17, "text": "BOLDER MOVES"}]}'
                ),
                expected_type=dict,
                max_tokens=2200,
                max_retries=2,
                system=build_creative_system("neutral"),
            )

        with L.step("parse_complement_plan"):
            plan_dict = dict(result)
            plan_dict["render_description"] = render_description
            try:
                plan = ComplementPlan.from_dict(plan_dict)
            except (ValueError, KeyError) as e:
                # Si el LLM devolvió un valor inesperado en un enum (ej: strategy
                # inválida), no perdemos todo el plan — degradamos con seguridad.
                L.warn(f"parse_complement_plan: valor inválido en la respuesta ({e}) — "
                       f"degradando a plan mínimo sin front_design")
                plan_dict["front_design"] = None
                plan = ComplementPlan.from_dict(plan_dict)
            L.ok(
                f"Plan de complementos — wordmark={plan.wordmark.text if plan.wordmark else None!r} "
                f"seal={plan.seal.text if plan.seal else None!r} "
                f"front={plan.front_design.strategy.value if plan.front_design else 'none'}"
            )

        return plan

    async def refine_composition(
        self,
        scene: dict,
        idea: Optional["DesignIdea"] = None,
        garment: str = "tshirt",
        style: str = "lineart",
        visual_tone: str = "",
        notas_previas: Optional[list] = None,
    ) -> list[dict]:
        """Un paso de refinamiento EN VIVO de la composición (F2).

        La IA mira el grafo que el creador ya está viendo y propone ajustes
        concretos —mover, escalar, rotar, cambiar texto, ajustar color— en forma
        de deltas. No devuelve un render: devuelve mutaciones. El worker las
        aplica sobre el grafo y las publica, así el cambio se ve al instante en
        vez de esperar otro ciclo de Flux.

        Que el LLM emita deltas (y no coordenadas libres inventadas) es lo que
        mantiene al agente dentro del sistema: no puede inventarse capas ni
        salir del lienzo, y cada cambio queda justificado con un `reason` que se
        le muestra a la persona.
        """
        L = _get_logger()
        cfg = await self._get_cfg()

        capas = _scene_view_lines(scene)
        if not capas:
            return []

        idea_txt = ""
        if idea is not None:
            idea_txt = (
                f"IDEA DE MERCH:\n"
                f"- nombre: {getattr(idea, 'nombre', '')}\n"
                f"- elemento central: {getattr(idea, 'elemento_central', '')}\n"
                f"- composición: {getattr(idea, 'fuente_narrativa', '')}\n"
                f"- técnica: {getattr(idea, 'tipo', '')}\n"
            )

        notas = ""
        if notas_previas:
            notas = "\nAJUSTES YA HECHOS (no los repitas):\n" + "\n".join(f"- {n}" for n in notas_previas[-6:])

        system_prompt = build_creative_system("neutral")
        with L.step("refine_composition"):
            result = await self._validator.call_with_validation(
                prompt=(
                    f"Eres el director de arte de MADWAYS y estás afinando una composición que el "
                    f"cliente está mirando AHORA MISMO en su pantalla. Se está imprimiendo sobre "
                    f"un {garment} (estilo {style}"
                    + (f", tono visual {visual_tone}" if visual_tone else "")
                    + ").\n\n"
                    f"{idea_txt}\n"
                    f"CAPAS ACTUALES (0..1 =normalizado; 0.5,0.5 =centro):\n" + "\n".join(capas) + "\n"
                    f"{notas}\n"
                    "Revisá la composición y devolvé HASTA 3 cambios concretos que la mejoren de verdad. "
                    "Priorizá, en este orden:\n"
                    "1. CAPAS QUE SE TAPAN entre sí o quedan pegadas al borde — separalas o llevá una al centro.\n"
                    "2. DESEQUILIBRIO — si todo está en un rincón, mové algo al lado opuesto.\n"
                    "3. JERARQUÍA — el texto principal (wordmark) no compite con el arte central: "
                    "separalo un poco o ajustá su tamaño.\n"
                    "4. TEXTOS — corregí un titular que sea genérico o ilegible por tamaño.\n"
                    "5. ESCALA — un extra minúsculo o gigante respecto al conjunto.\n\n"
                    "REGLAS ESTRICTAS:\n"
                    "- Usá SOLO ids que aparezcan en la lista de capas.\n"
                    "- Sólo op='update_layer'. Para mover/rotar/escalar, dentro de payload.set.transform.\n"
                    "- x e y entre 0.12 y 0.88. escala entre 0.5 y 1.8. rotacion entre -25 y 25.\n"
                    "- Para cambiar el texto: payload.set.text. Para el color: payload.set.fill (RGBA).\n"
                    "- No hagas cambios cosméticos si la composición ya está bien: devolvé [].\n"
                    "- Cada cambio necesita un 'reason' de UNA frase en español explicando el porqué.\n\n"
                    "Responde SOLO con un array JSON válido, sin markdown:\n"
                    '[{"op":"update_layer","payload":{"id":"wordmark","set":'
                    '{"transform":{"x":0.5,"y":0.82,"scale":0.95}}},"reason":"baja el titular para que respire el arte"}]'
                ),
                expected_type=list,
                max_tokens=700,
                max_retries=2,
                temperature=0.5,
                system=system_prompt,
            )

        deltas = _sanitize_deltas(result, {(l.get("id")) for l in (scene or {}).get("layers", [])})
        L.ok(f"Agente proposing {len(deltas)} ajuste(s) en vivo")
        return deltas

    async def ping(self) -> dict:
        L = _get_logger()
        cfg = await self._get_cfg()
        try:
            headers = {}
            if cfg.token:
                headers["Authorization"] = f"Bearer {cfg.token}"
            async with httpx.AsyncClient(timeout=5.0) as c:
                r = await c.get(f"{cfg.url}/api/tags", headers=headers)
            models = [m["name"] for m in r.json().get("models", [])]

            vram_free_mb  = 0
            vram_total_mb = 0
            try:
                async with httpx.AsyncClient(timeout=5.0) as c:
                    ps = await c.get(f"{cfg.url}/api/ps", headers=headers)
                if ps.status_code == 200:
                    for m in ps.json().get("models", []):
                        size_vram = m.get("size_vram", 0)
                        # FIX v22: VRAM total ya no está hardcodeada a 6140 MB (RTX 4050).
                        # Se obtiene desde ComfyUI /system_stats para ser agnóstico a la GPU.
                        try:
                            import httpx as _httpx
                            _comfyui_url = __import__("os").getenv("COMFYUI_URL", "http://comfyui:18188")
                            async with _httpx.AsyncClient(timeout=3.0) as _c:
                                _stats = (await _c.get(f"{_comfyui_url}/system_stats")).json()
                            _sys = _stats.get("system", {})
                            _devs = _stats.get("devices", [])
                            _vt_bytes = (
                                _devs[0].get("vram_total", 0) if _devs
                                else _sys.get("vram_total", 0)
                            )
                            vram_total_mb = _vt_bytes // 1024 // 1024 if _vt_bytes > 0 else 6144
                        except Exception:
                            vram_total_mb = 6144  # fallback conservador
                        vram_free_mb = max(0, vram_total_mb - size_vram // 1024 // 1024)
            except Exception:
                pass

            L.debug(f"Ping OK — modo={cfg.mode.value}  modelos={models}  VRAM libre={vram_free_mb}MB")
            # v59.2: incluir el modelo configurado (cfg.model) además de la
            # lista de modelos descargados — antes el frontend no tenía forma
            # de saber si EL modelo que la app va a usar está realmente
            # disponible, solo que Ollama respondía. "Ollama arriba" y
            # "el modelo correcto está descargado" son cosas distintas.
            _model_ready = any(
                m == cfg.model or m.split(":")[0] == cfg.model.split(":")[0]
                for m in models
            )
            return {
                "ok": True, "models": models,
                "url": cfg.url, "mode": cfg.mode.value, "model": cfg.model,
                "model_ready": _model_ready,
                "vram_free_mb": vram_free_mb,
                "vram_total_mb": vram_total_mb,
            }
        except Exception as e:
            L.warn(f"Ping falló: {type(e).__name__}: {e}  url={cfg.url}  modo={cfg.mode.value}")
            return {"ok": False, "error": str(e), "url": cfg.url, "mode": cfg.mode.value,
                    "model": cfg.model, "model_ready": False,
                    "vram_free_mb": 0, "vram_total_mb": 0}

    async def unload(self) -> None:
        L   = _get_logger()
        cfg = await self._get_cfg()
        try:
            headers = {"Content-Type": "application/json"}
            if cfg.token:
                headers["Authorization"] = f"Bearer {cfg.token}"
            async with httpx.AsyncClient(timeout=20.0) as c:
                await c.post(
                    f"{cfg.url}/api/generate",
                    headers=headers,
                    json={"model": cfg.model, "keep_alive": 0, "prompt": "", "stream": False},
                )
            L.ok("Modelo descargado de VRAM (keep_alive=0)")
        except Exception as e:
            L.warn(f"Error al descargar de VRAM: {type(e).__name__}: {e}")


# ── Prompt templates para temáticas sin restricciones ─────────────────────

UNRESTRICTED_THEMES = {
    "kamasutra": {
        "name": "Arte Erótico / Kamasutra",
        "system_note": (
            "Genera diseños de arte erótico inspirados en el Kamasutra, tantra y arte sensual clásico. "
            "Estilo artístico: ilustración de líneas elegantes, inspirado en pinturas de Rajput y miniatura india, "
            "arte nouveau sensual, grabados clásicos eróticos japoneses (shunga). "
            "Diseños artísticos y estéticos — no pornografía explícita sino arte erótico elevado. "
            "Énfasis en composición, líneas, siluetas y sensualidad artística."
        ),
        "prompt_suffix": (
            "erotic art illustration, Kamasutra inspired, elegant line art, "
            "sensual silhouettes, tantric art motifs, Rajput miniature painting style, "
            "art nouveau erotica, shunga inspired, tasteful and artistic, "
            "white background, print ready"
        ),
    },
    "dark_occult": {
        "name": "Oscuro / Occult",
        "system_note": "Diseños oscuros, ocultismo, heavy metal, gótico extremo, satanismo estético.",
        "prompt_suffix": (
            "dark occult art, pentagram geometric, skull and bones detailed illustration, "
            "heavy metal album art style, gothic horror, death metal aesthetic, "
            "black ink detailed engraving, dark symbols, demonic art, "
            "white background, DTG print ready"
        ),
    },
    "psychedelic_adult": {
        "name": "Psicodélico Adulto",
        "system_note": "Arte psicodélico para adultos, referencias a drogas, expansión de conciencia, acid art.",
        "prompt_suffix": (
            "psychedelic trippy art, LSD inspired visuals, mushroom motifs, "
            "third eye mystical, acid art poster style, mind expansion visuals, "
            "vibrant neon colors on white background, counterculture art"
        ),
    },
}
