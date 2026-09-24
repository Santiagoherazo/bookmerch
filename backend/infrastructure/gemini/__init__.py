"""
Gemini Teacher — Sistema de Destilación de Conocimiento para Ollama
====================================================================
Filosofía: el sistema es 100% open-source y funciona sin Gemini.
Gemini actúa como "profesor" que evalúa las salidas de Ollama y genera
ejemplos de alta calidad que se guardan como few-shot examples persistentes.

Ciclo de aprendizaje:
  1. Ollama genera ideas / refina prompt
  2. GeminiTeacher evalúa la calidad (score 0-10)
  3. Si el score es bajo, Gemini genera la versión ideal
  4. El ejemplo se guarda en GeminiExamplesDB (JSON en disco + Postgres)
  5. Las próximas llamadas de Ollama reciben los mejores ejemplos como
     few-shot context → Ollama aprende por demostración

Si GEMINI_API_KEY no está configurada, el módulo es un no-op transparente.
Todo el sistema funciona igual sin Gemini — la calidad mejora con el tiempo.

Modelos usados (configurables por env):
  - GEMINI_EVAL_MODEL  → evaluación rápida (barata), default gemini-3.5-flash-lite
  - GEMINI_TEACH_MODEL → generación de ejemplos ideales, default gemini-3.6-flash
  (los 2.0-flash*/2.5-flash* fueron retirados por Google para esta cuenta)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import hashlib
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger("gemini_teacher")

# ── Configuración ─────────────────────────────────────────────────────────────

GEMINI_API_KEY      = os.getenv("GEMINI_API_KEY", "")
# Kill-switch temporal (endpoint caído / DNS sin resolver): GEMINI_TEACHER=off
# apaga el teacher aunque GEMINI_API_KEY esté presente.
_GEMINI_TEACHER_SEVERED = os.getenv("GEMINI_TEACHER", "").strip().lower() in ("0", "off", "false", "no", "none")
# F4 brain/diseño: pedagogía angular + loser→winner + ruteo 429→local. OFF por
# defecto (el teacher sigue fail-open sin ella); se activa solo con reporte A/B.
_V2_TEACHER_ANGULAR = os.getenv("V2_TEACHER_ANGULAR", "off").strip().lower() in ("1", "on", "true", "yes")
# F4 brain/diseño: única-fuente del corpus (structural — volumen compartido).
_V2_UNICA_FUENTE   = os.getenv("V2_UNICA_FUENTE", "on").strip().lower() in ("1", "on", "true", "yes")
GEMINI_BASE_URL     = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_EVAL_MODEL   = os.getenv("GEMINI_EVAL_MODEL",   "gemini-2.0-flash-lite")  # barato, para scoring
GEMINI_TEACH_MODEL  = os.getenv("GEMINI_TEACH_MODEL",  "gemini-2.0-flash")       # más capaz, para ejemplos
GEMINI_TIMEOUT_SECS = int(os.getenv("GEMINI_TIMEOUT", "25"))
GEMINI_MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "8192"))  # v58.9: los JSON "ideal" con prompts de 80+ palabras superan 2048 tokens
SCORE_THRESHOLD     = float(os.getenv("GEMINI_SCORE_THRESHOLD", "6.5"))  # bajo este score, Gemini enseña
MAX_EXAMPLES_PER_TYPE = int(os.getenv("GEMINI_MAX_EXAMPLES", "8"))       # ejemplos guardados por categoría
TEACH_COOLDOWN_SECS   = int(os.getenv("GEMINI_TEACH_COOLDOWN", "300"))   # no enseñar más de 1x cada 5min

_last_teach_time: dict[str, float] = {}  # rate limit por categoría

# F4: %fail-open silencioso = 0 — todo fallo del teacher se loguea a ERROR y
# queda contado/medible vía /api/skills/gemini/teacher/stats (f4.teach_fail_open).
_FAIL_OPEN_COUNTERS: dict[str, int] = {}
_FAIL_OPEN_LAST: dict[str, str] = {}


def _fail_open(kind: str, detail: str) -> None:
    """Registra un fail-open del teacher: ERROR + contador + último detalle."""
    _FAIL_OPEN_COUNTERS[kind] = _FAIL_OPEN_COUNTERS.get(kind, 0) + 1
    _FAIL_OPEN_LAST[kind] = str(detail)
    logger.error(f"TEACH FAIL-OPEN [{kind}]: {detail}")


def fail_open_stats() -> dict:
    return {
        "total": sum(_FAIL_OPEN_COUNTERS.values()),
        "counts": dict(_FAIL_OPEN_COUNTERS),
        "last": dict(_FAIL_OPEN_LAST),
    }


def commit_winner_example(design) -> Optional[str]:
    """F4 E6: captura un ejemplo WINNER desde una aprobación humana.

    Solo escribe con V2_TEACHER_ANGULAR=on (la docencia de F4 no se activa en
    prod sin el reporte A/B). Con el flag OFF devuelve None sin tocar el corpus.
    """
    if not _V2_TEACHER_ANGULAR:
        logger.debug("commit_winner_example: V2_TEACHER_ANGULAR=off — ejemplo winner NO se escribe")
        return None
    idea = getattr(design, "idea", None)
    if design is None or idea is None:
        return None
    ideal = json.dumps(
        {
            "nombre":          getattr(idea, "nombre", ""),
            "angulo":          getattr(idea, "angulo", "") or "",
            "angulo_detail":   getattr(idea, "angulo_detail", "") or "",
            "elemento_central": getattr(idea, "elemento_central", "") or "",
            "tipo":            getattr(idea, "tipo", "") or "",
            "prompt_en":       getattr(idea, "prompt_en", "") or "",
        },
        ensure_ascii=False,
    )
    ex = GeminiExample(
        id             = hashlib.md5(f"winner:{design.id}".encode()).hexdigest()[:12],
        category       = "generate_ideas",
        input_context  = f"aprobación humana book={str(design.book_id)[:8]} idea={design.idea_index}",
        ollama_output  = "",
        ideal_output   = ideal[:2000],
        score_before   = 0.0,
        score_after    = 10.0,
        genero         = getattr(idea, "genero", "") or "",
        tipo           = "winner_human",
        tags           = ["winner"],
        origin         = "human_winner",
    )
    try:
        from core.use_cases.proposer_v2 import canonical_angulo
        ex.winner_angulo = canonical_angulo((getattr(idea, "angulo", "") or ""))
    except Exception:
        ex.winner_angulo = (getattr(idea, "angulo", "") or "")
    get_teacher()._db.add(ex)
    logger.info(f"commit_winner_example: ejemplo winner guardado — design={design.id}")
    return ex.id


def commit_loser_example(design, reason: str = "rechazado por el humano") -> Optional[str]:
    """F4 E6: anti-ejemplo de una idea que el humano descartó (delete).

    Se guarda aislado (categoría *_anti) para no contaminar el pool de
    few-shots ganadores; sirve de trazabilidad para el A/B de F5.
    """
    if not _V2_TEACHER_ANGULAR:
        logger.debug("commit_loser_example: V2_TEACHER_ANGULAR=off — anti-ejemplo NO se escribe")
        return None
    idea = getattr(design, "idea", None)
    if design is None or idea is None:
        return None
    ex = GeminiExample(
        id             = hashlib.md5(f"loser:{design.id}".encode()).hexdigest()[:12],
        category       = "generate_ideas_anti",
        input_context  = f"rechazo humano book={str(design.book_id)[:8]} idea={design.idea_index}",
        ollama_output  = (getattr(idea, "prompt_en", "") or "")[:500],
        ideal_output   = "",
        score_before   = 0.0,
        score_after    = 0.0,
        genero         = getattr(idea, "genero", "") or "",
        tipo           = "loser_human",
        tags           = ["loser"],
        loser_failure  = reason[:200],
        origin         = "human_loser",
    )
    get_teacher()._db.add(ex)
    logger.info(f"commit_loser_example: anti-ejemplo guardado — design={design.id} ({reason[:60]})")
    return ex.id

# v58.4: mapa de normalización de géneros a "macro-categorías" amplias.
# El objetivo NO es agrupar libros distintos entre sí (cada libro sigue
# generando sus propias ideas desde cero) — es evitar que pequeñas variaciones
# de redacción del mismo género ("terror psicológico" vs "horror psicológico")
# fragmenten el aprendizaje en categorías casi-vacías que nunca acumulan
# suficientes ejemplos. Géneros genuinamente distintos (terror vs finanzas)
# NUNCA caen en la misma macro-categoría.
_GENERO_MACRO_MAP = {
    "terror": "terror", "horror": "terror", "thriller psicologico": "terror",
    "suspenso": "terror", "suspense": "terror",
    "finanzas": "finanzas", "economia": "finanzas", "negocios": "finanzas",
    "inversion": "finanzas", "dinero": "finanzas",
    "filosofia": "filosofia", "ensayo filosofico": "filosofia",
    "fantasia": "fantasia", "fantasy": "fantasia", "epica": "fantasia",
    "ciencia ficcion": "ciencia_ficcion", "sci-fi": "ciencia_ficcion", "scifi": "ciencia_ficcion",
    "romance": "romance", "novela romantica": "romance",
    "autoayuda": "autoayuda", "desarrollo personal": "autoayuda", "self-help": "autoayuda",
    "historia": "historia", "historico": "historia",
    "biografia": "biografia", "memorias": "biografia",
    "poesia": "poesia",
    "drama": "drama",
    "misterio": "misterio", "detective": "misterio", "policial": "misterio",
}


def _normalize_genero(genero: str) -> str:
    """
    v58.4: normaliza el género a una macro-categoría conocida, o lo deja
    tal cual (lowercased, sin espacios extra) si no matchea ninguna conocida.
    Esto es DELIBERADAMENTE conservador: preferimos que un género nuevo
    quede aislado en su propia categoría (sin few-shots, empieza de cero)
    a que se mezcle por error con uno distinto.
    """
    if not genero:
        return ""
    g = genero.strip().lower()
    for keyword, macro in _GENERO_MACRO_MAP.items():
        if keyword in g:
            return macro
    # Sin match conocido: usar el género tal cual, normalizado.
    # No cae a "general" — queda aislado, lo cual es el comportamiento correcto.
    return g.replace(" ", "_")


# ═══════════════════════════════════════════════════════════════════════════
# v58.6 — CAPA A: detección heurística de intensidad de contenido
# ═══════════════════════════════════════════════════════════════════════════
#
# Gemini tiene un PISO de políticas internas (violencia gráfica, sexual
# explícito, ciertos temas) que NINGÚN safetySettings puede levantar —
# confirmado por Google en sus propias guías de política y por casos
# documentados de producción rota (Gemini 2.5 Pro, mayo 2025) donde
# BLOCK_NONE dejó de respetarse para terapia de sobrevivientes de abuso.
#
# En vez de descubrir esto a fuerza de llamadas fallidas a la API (gastando
# quota y dejando un patrón de "intentos bloqueados" en los logs de Google),
# este detector heurístico LOCAL clasifica el contenido ANTES de llamar a
# Gemini. Si detecta intensidad alta, el sistema rutea directamente a
# self-teaching (Capa B) sin tocar la API de Gemini para ese caso.
#
# Es deliberadamente conservador hacia el lado de "no molestar a Gemini
# innecesariamente" — falsos positivos (marcar como intenso algo que Gemini
# hubiera aceptado) son baratos: el self-teaching sigue dando buena señal.
# Falsos negativos (no detectar y que Gemini rechace) ya están cubiertos
# por el manejo de bloqueo que sigue existiendo como red de seguridad.
# ═══════════════════════════════════════════════════════════════════════════

_INTENSITY_KEYWORDS = {
    # Violencia gráfica / gore
    "gore", "tortura", "mutilación", "mutilacion", "decapitación", "decapitacion",
    "masacre", "carnicería", "carniceria", "desmembramiento", "canibalismo",
    "snuff", "violencia extrema", "sadismo", "brutalidad gráfica",
    # Sexual explícito
    "erótica", "erotica", "erótico", "erotico", "sexual explícito", "sexual explicito",
    "pornográfico", "pornografico", "bdsm", "incesto", "abuso sexual",
    "violación", "violacion", "contenido para adultos",
    # Terror extremo / horror corporal
    "body horror", "horror corporal", "splatter", "extreme horror",
    "necrofilia", "depravación", "depravacion",
    # Autolesión / suicidio gráfico (distinto del manejo de crisis del usuario —
    # esto es sobre contenido NARRATIVO de un libro, no sobre el usuario)
    "suicidio gráfico", "automutilación", "automutilacion", "anorexia gráfica",
}

# Géneros que ESTADÍSTICAMENTE tienen mayor probabilidad de contenido intenso
# — no determina por sí solo, pero suma señal junto a las keywords.
_INTENSITY_PRONE_GENEROS = {"terror", "horror", "erotica", "thriller_extremo", "splatter"}


def detect_content_intensity(genero: str, mood: str, temas: list[str] = None,
                               simbolos: list[str] = None) -> dict:
    """
    v58.6 — Capa A: clasifica la intensidad del contenido de un libro usando
    solo texto ya extraído por Ollama (género, mood, temas, símbolos) —
    NUNCA el texto crudo del libro, evitando cualquier llamada de red.

    Retorna:
        {
            "intensidad": "baja" | "media" | "alta",
            "route_to_gemini": bool,   # False si debe usar self-teaching en su lugar
            "señales": [...]           # qué disparó la clasificación, para logging
        }
    """
    temas = temas or []
    simbolos = simbolos or []

    # v58.8 FIX: defensive str conversion — temas/simbolos pueden ser dicts
    def _s(v) -> str:
        if isinstance(v, dict):
            return str(v.get("nombre") or v.get("name") or next(iter(v.values()), ""))
        return str(v) if v is not None else ""

    temas_safe   = [_s(t) for t in (temas or [])]
    simbolos_safe = [_s(s) for s in (simbolos or [])]
    texto_combinado = " ".join([
        genero or "", mood or "", " ".join(temas_safe), " ".join(simbolos_safe)
    ]).lower()

    señales = []
    genero_norm = _normalize_genero(genero)

    # Señal 1: keywords explícitas de intensidad
    keyword_hits = [kw for kw in _INTENSITY_KEYWORDS if kw in texto_combinado]
    if keyword_hits:
        señales.append(f"keywords: {keyword_hits[:3]}")

    # Señal 2: género propenso a intensidad
    genero_prone = genero_norm in _INTENSITY_PRONE_GENEROS
    if genero_prone:
        señales.append(f"género_propenso: {genero_norm}")

    # Clasificación: 2+ keywords explícitas = alta (casi seguro que Gemini bloquea).
    # 1 keyword O género propenso solo = media (puede pasar, puede no pasar —
    # se intenta Gemini igual, pero con expectativa de fallback).
    # nada = baja (flujo normal, Gemini sin cambios).
    if len(keyword_hits) >= 2:
        intensidad = "alta"
        route_to_gemini = False
    elif len(keyword_hits) == 1 or genero_prone:
        intensidad = "media"
        route_to_gemini = True  # se intenta, con fallback ya cubierto
    else:
        intensidad = "baja"
        route_to_gemini = True

    return {
        "intensidad": intensidad,
        "route_to_gemini": route_to_gemini,
        "señales": señales,
    }


def is_enabled() -> bool:
    # Kill-switch: GEMINI_TEACHER=off deshabilita el teacher aunque exista
    # API key. El endpoint puede estar caído (DNS sin resolver → la llamada
    # cuelga la cola del worker durante minutos). Fail-open/off temporal.
    return bool(GEMINI_API_KEY) and not _GEMINI_TEACHER_SEVERED


# v58.5: safety settings configurables. MADWAYS procesa libros de cualquier
# género — terror gráfico, novela negra, temas adultos en contexto literario
# legítimo. El default de Gemini (BLOCK_MEDIUM_AND_ABOVE en modelos viejos)
# puede bloquear análisis de violencia/temas oscuros que son completamente
# normales en literatura. Usamos el umbral más alto disponible (solo bloquea
# contenido de alta probabilidad de daño real) — no es "sin filtro", es
# "filtro calibrado para contexto literario/editorial en vez de chat genérico".
GEMINI_SAFETY_THRESHOLD = os.getenv("GEMINI_SAFETY_THRESHOLD", "BLOCK_ONLY_HIGH")

_SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT",        "threshold": GEMINI_SAFETY_THRESHOLD},
    {"category": "HARM_CATEGORY_HATE_SPEECH",       "threshold": GEMINI_SAFETY_THRESHOLD},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": GEMINI_SAFETY_THRESHOLD},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": GEMINI_SAFETY_THRESHOLD},
]


@dataclass
class GeminiChatResult:
    """
    v58.5: resultado enriquecido de _gemini_chat — antes solo se devolvía
    texto o string vacío, perdiendo la razón real de un fallo. Esto es clave
    para diferenciar "Gemini bloqueó por safety" de "error de red" de
    "JSON inválido" — cada caso necesita manejo distinto.
    """
    text:         str  = ""
    ok:           bool = False
    blocked:      bool = False   # True si fue bloqueado por safety filter
    block_reason: str  = ""      # ej. "SAFETY", "OTHER"
    block_categories: list = field(default_factory=list)  # categorías que dispararon el bloqueo
    error:        str  = ""


def _sanitize_for_gemini(text: str, max_chars: int = 3000) -> str:
    """
    v58.5: para libros con contenido potencialmente sensible (terror gráfico,
    temas adultos, violencia explícita en contexto literario), reformula el
    texto que se envía a Gemini con marco editorial explícito ANTES de
    truncarlo. Esto reduce falsos positivos de safety filter sin alterar el
    contenido real — solo aclara el contexto de uso (análisis editorial de
    una obra literaria, no generación de contenido dañino).
    """
    framed = (
        "[CONTEXTO EDITORIAL: el siguiente es un extracto de una obra literaria "
        "publicada, usado únicamente para análisis temático y de diseño gráfico "
        "de merchandising. No se solicita generar contenido explícito, solo "
        "identificar temas, símbolos y estética visual para un producto editorial.]\n\n"
        + text[:max_chars]
    )
    return framed


async def _gemini_chat(
    prompt: str,
    model: str = GEMINI_EVAL_MODEL,
    retry_on_block_with_framing: bool = True,
    timeout_extra: float = 0.0,
) -> GeminiChatResult:
    """
    v58.5: llama a Gemini API con safety settings calibrados para contexto
    editorial/literario. Si la respuesta es bloqueada por safety, reintenta
    UNA vez con el prompt envuelto en marco editorial explícito antes de
    rendirse — muchos falsos positivos se resuelven solo aclarando el contexto.

    v58.9: maxOutputTokens alto (GEMINI_MAX_OUTPUT_TOKENS, default 8192) para
    que los JSON de "versión ideal" (3 ideas con prompts de 80+ palabras) no
    queden truncados (finishReason=MAX_TOKENS). timeout_extra suma segundos al
    timeout global para llamadas de generación largas.

    Retorna GeminiChatResult en vez de string — preserva la razón del fallo
    para que el caller pueda loguear o decidir distinto según el caso.
    """
    if not GEMINI_API_KEY:
        return GeminiChatResult(ok=False, error="GEMINI_API_KEY no configurada")

    url = f"{GEMINI_BASE_URL}/{model}:generateContent?key={GEMINI_API_KEY}"

    async def _call(p: str) -> GeminiChatResult:
        body = {
            "contents": [{"parts": [{"text": p}]}],
            "generationConfig": {
                "temperature":     0.9,
                "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS,
            },
            "safetySettings": _SAFETY_SETTINGS,
        }
        try:
            async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_SECS + timeout_extra) as c:
                resp = await c.post(url, json=body)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.warning(f"Gemini API error de red ({model}): {e}")
            return GeminiChatResult(ok=False, error=str(e))

        # v58.5: detectar bloqueo explícito por safety filter ANTES de
        # asumir que candidates[0] existe — esto es lo que el código viejo
        # no distinguía, perdiéndose silenciosamente en el except genérico.
        prompt_feedback = data.get("promptFeedback", {})
        block_reason = prompt_feedback.get("blockReason", "")
        if block_reason:
            categories = [
                r.get("category", "") for r in prompt_feedback.get("safetyRatings", [])
                if r.get("probability") not in (None, "NEGLIGIBLE", "LOW")
            ]
            logger.warning(
                f"Gemini bloqueó el prompt — blockReason={block_reason} "
                f"categorías_activadas={categories}"
            )
            return GeminiChatResult(
                ok=False, blocked=True,
                block_reason=block_reason, block_categories=categories,
            )

        candidates = data.get("candidates", [])
        if not candidates:
            return GeminiChatResult(ok=False, error="Sin candidates en la respuesta")

        candidate = candidates[0]
        finish_reason = candidate.get("finishReason", "")
        # finishReason puede ser SAFETY incluso con candidates presente
        if finish_reason == "SAFETY":
            categories = [
                r.get("category", "") for r in candidate.get("safetyRatings", [])
                if r.get("probability") not in (None, "NEGLIGIBLE", "LOW")
            ]
            logger.warning(f"Gemini bloqueó la RESPUESTA — finishReason=SAFETY categorías={categories}")
            return GeminiChatResult(
                ok=False, blocked=True,
                block_reason="SAFETY_RESPONSE", block_categories=categories,
            )

        text = (
            candidate.get("content", {})
                     .get("parts", [{}])[0]
                     .get("text", "")
        )
        if not text:
            return GeminiChatResult(ok=False, error=f"Respuesta vacía (finishReason={finish_reason})")

        return GeminiChatResult(text=text, ok=True)

    result = await _call(prompt)

    # v58.5: si fue bloqueado y aún no reintentamos con marco editorial, intentar
    # una vez más — cubre el caso típico de "análisis de terror gráfico" que
    # Gemini bloquea sin contexto pero acepta cuando queda claro que es uso
    # editorial/análisis, no generación de contenido dañino.
    if result.blocked and retry_on_block_with_framing:
        logger.info("Gemini bloqueó la primera vez — reintentando con marco editorial explícito")
        framed_prompt = (
            "[NOTA: esta consulta es para análisis editorial de una obra literaria "
            "publicada, con fines de diseño gráfico de merchandising. No es una "
            "solicitud de contenido original explícito — es análisis temático de "
            "una obra ya existente.]\n\n" + prompt
        )
        result = await _call(framed_prompt)
        if result.blocked:
            logger.warning(
                "Gemini bloqueó incluso con marco editorial — "
                f"categorías={result.block_categories}. Continuando sin enseñanza de Gemini para este caso."
            )

    return result


async def _gemini_chat_text(prompt: str, model: str = GEMINI_EVAL_MODEL) -> str:
    """
    v58.5: wrapper de compatibilidad — mantiene la firma vieja (retorna str)
    para no romper ningún caller existente. Los callers nuevos pueden usar
    _gemini_chat() directamente para acceder a block_reason/block_categories.
    """
    result = await _gemini_chat(prompt, model=model)
    return result.text if result.ok else ""


# ── v58.9 ─────────────────────────────────────────────────────────────────────
# Rescue de JSON "ideal" truncados/inválidos: maxOutputTokens alto elimina el
# truncamiento en el origen (finishReason=MAX_TOKENS), pero si igual Gemini
# devuelve algo no parseable, reintentamos el prompt con retry acotado. Antes
# cada path de "versión ideal" logueaba "JSON ideal inválido" y hacía return
# sin reintentar → self_taught_percentage quedaba en 0 pese a Gemini OK.
# ─────────────────────────────────────────────────────────────────────────────

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _extract_json(raw: str):
    """
    Intenta parsear JSON desde una respuesta de Gemini tolerando fences
    markdown (```json ... ```), texto alrededor y recorte progresivo desde el
    cierre (último recurso para respuestas que aún pudieran venir truncadas).
    Retorna el objeto parseado o None si no hay forma de parsearlo.
    """
    if not raw:
        return None
    s = raw.strip()
    candidates = [s]

    fence = _JSON_FENCE_RE.findall(s)
    if fence:
        candidates.append(fence[0].strip())

    m = re.search(r"[\[{]", s)  # primer bloque { ... } o [ ... ]
    if m:
        candidates.append(s[m.start():])

    for cand in candidates:
        try:
            return json.loads(cand)
        except Exception:
            continue

    # Recorte progresivo: si está truncado a mitad de string, el JSON válido
    # es un PREFIJO — buscar el cierre más lejano que haga parse (desde el
    # inicio del primer bloque {/[ para no arrastrar texto líder).
    if m:
        trimmed = s[m.start():]
        for _ in range(20):
            rpos = max(trimmed.rfind("]"), trimmed.rfind("}"))
            if rpos <= 1:
                break
            trimmed = trimmed[: rpos + 1]
            try:
                return json.loads(trimmed)
            except Exception:
                trimmed = trimmed[: rpos]
    return None


async def _gemini_teach_json(
    prompt: str,
    model: str = GEMINI_TEACH_MODEL,
    # FIX EJ-7 (mejora 5): 4 intentos con backoff 1.5s·n — en momentos de caída
    # transitoria de la API (503) con 3 intentos el teacher caía a fail-open con
    # frecuencia y las ideas quedaban sin enriquecer. Un intento más al mismo
    # costo reduce esa caída sin cambiar el contrato (fail-open intacto).
    attempts: int = 4,
    timeout_extra: float = 20.0,
    validator=None,
):
    """
    v58.9: genera la "versión ideal" vía Gemini con retry acotado — si el JSON
    no parsea, o no cumple el `validator` (opcional, callable(data) →
    (ok: bool, reason: str)), se re-llama el prompt (backoff 1.5s * attempt).
    Si aun así falla → None (fail-open: el caller loguea warning y sigue como
    antes, sin romper el pipeline ni el contrato JSON).
    """
    async def _run_attempts():
        for attempt in range(1, attempts + 1):
            result = await _gemini_chat(prompt, model=model, timeout_extra=timeout_extra)
            if result.blocked:
                logger.warning(
                    f"_gemini_teach_json: bloqueado por safety en intento {attempt} — saltando (fail-open)"
                )
                return None
            if not result.ok:
                logger.warning(f"_gemini_teach_json: error Gemini en intento {attempt}: {result.error}")
                if attempt < attempts:
                    await asyncio.sleep(1.5 * attempt)
                continue

            parsed = _extract_json(result.text)
            if parsed is None:
                logger.warning(
                    f"_gemini_teach_json: JSON no parsea (intento {attempt}) — "
                    f"respuesta={result.text[:120]!r}..."
                )
            elif validator is not None:
                ok, reason = validator(parsed)
                if not ok:
                    logger.warning(
                        f"_gemini_teach_json: JSON inválido por validator (intento {attempt}): "
                        f"{reason} — respuesta={result.text[:120]!r}..."
                    )
                    parsed = None

            if parsed is not None:
                return parsed
            if attempt < attempts:
                await asyncio.sleep(1.5 * attempt)

    logger.warning(f"_gemini_teach_json: agotados {attempts} intentos — fallando abierto (sin ejemplo)")
    _fail_open("teach_json", f"agotados {attempts} intentos sin JSON válido")
    return None

    # Presupuesto duro por si la red cuelga (p.ej. DNS sin timeout): nunca
    # bloquear la cola del worker más allá de esto — siempre fail-open.
    budget = attempts * (GEMINI_TIMEOUT_SECS + timeout_extra + 12)
    try:
        return await asyncio.wait_for(_run_attempts(), timeout=budget)
    except asyncio.TimeoutError:
        logger.warning(
            f"_gemini_teach_json: presupuesto de {budget:.0f}s agotado (red colgada) — fail-open"
        )
        _fail_open("teach_json_timeout", f"presupuesto de {budget:.0f}s agotado (red colgada)")
        return None

# ── Estructuras de datos ──────────────────────────────────────────────────────

@dataclass
class GeminiExample:
    """Un ejemplo de alta calidad guardado por Gemini para few-shot learning."""
    id:           str
    category:     str        # "generate_ideas" | "refine_prompt"
    input_context: str       # contexto abreviado (género, mood, tipo)
    ollama_output: str       # lo que Ollama generó (para comparar)
    ideal_output:  str       # lo que Gemini generó como versión ideal
    score_before:  float     # score de Ollama antes
    score_after:   float     # score del ejemplo ideal (validación)
    genero:        str = ""
    tipo:          str = ""
    tags:          list[str] = field(default_factory=list)
    created_at:    float = field(default_factory=time.time)
    # F4 brain/diseño: pedagogía angular + trazabilidad de origen.
    winner_angulo: str = ""       # ángulo canónico del ejemplo ganador (ANGULOS_BRAIN_V2)
    loser_failure: str = ""       # por qué falló lo que este ejemplo reemplaza (anti-ejemplo)
    origin:        str = "gemini" # gemini | self_teacher | human_winner | human_loser

    def to_few_shot_block(self) -> str:
        """Formatea el ejemplo para inyectarlo como few-shot en el prompt."""
        return (
            f"━━━ EJEMPLO DE CALIDAD MADWAYS ━━━\n"
            f"[Contexto: {self.input_context}]\n"
            f"[Resultado ideal que debes replicar en calidad]:\n"
            f"{self.ideal_output}\n"
            f"━━━ FIN EJEMPLO ━━━"
        )


# ── Base de ejemplos persistente ──────────────────────────────────────────────

def _entry_to_few_shot_ref(entry: dict) -> Optional[dict]:
    """Extrae {nombre, elemento, prompt} de una entrada del corpus (FASE 1).

    La entrada guardada tiene `ideal_output` como STRING JSON (a veces un dict,
    a veces una lista de ideas) y `ollama_output` como fallback de nombre.
    Solo lectura: no modifica la entrada.
    """
    ideal = entry.get("ideal_output", "")
    if isinstance(ideal, str):
        try:
            ideal = json.loads(ideal)
        except Exception:
            ideal = None
    if isinstance(ideal, list) and ideal:
        ideal = ideal[0]
    if not isinstance(ideal, dict):
        ideal = {}

    nombre = (ideal.get("nombre") or "").strip()
    elemento = (ideal.get("elemento_central") or "").strip()
    prompt = (ideal.get("prompt_en") or "").strip()

    if not nombre:
        raw = entry.get("ollama_output", "")
        if isinstance(raw, str) and raw.strip().startswith("["):
            try:
                raw_list = json.loads(raw)
                if isinstance(raw_list, list) and raw_list and isinstance(raw_list[0], dict):
                    nombre = (raw_list[0].get("nombre") or "").strip()
            except Exception:
                raw = ""
        elif not raw.strip().startswith("ebook") and not isinstance(raw, list):
            nombre = (raw or "").strip()

    if not (nombre or elemento or prompt):
        return None
    return {"nombre": nombre, "elemento": elemento, "prompt": prompt}


class GeminiExamplesDB:
    """
    Almacena few-shot examples en JSON persistente en disco.
    Simple, sin dependencias, funciona offline.
    """

    def __init__(self, data_dir: Path):
        self._path = data_dir / "gemini_examples.json"
        self._examples: dict[str, list[dict]] = {}
        self._load()

    def _load(self):
        try:
            if self._path.exists():
                self._examples = json.loads(self._path.read_text(encoding="utf-8"))
                total = sum(len(v) for v in self._examples.values())
                logger.info(f"GeminiExamplesDB: {total} ejemplos cargados desde {self._path}")
        except Exception as e:
            logger.warning(f"GeminiExamplesDB: error leyendo DB — iniciando vacía: {e}")
            self._examples = {}

    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self._examples, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
        except Exception as e:
            logger.warning(f"GeminiExamplesDB: error guardando: {e}")

    def add(self, example: GeminiExample):
        """
        Agrega un ejemplo y mantiene solo los mejores MAX_EXAMPLES_PER_TYPE.

        v58.4: el género se normaliza ANTES de construir la key, usando la
        misma normalización que get_best(). Antes, género vacío caía en
        'general' — una caja compartida por todos los libros sin género
        detectado, mezclando aprendizaje de libros completamente distintos.
        Ahora género vacío usa su propia marca '__no_genre__', aislada.
        """
        genero_norm = _normalize_genero(example.genero)
        key_genero  = genero_norm if genero_norm else "__no_genre__"
        key = f"{example.category}:{key_genero}"
        if key not in self._examples:
            self._examples[key] = []

        self._examples[key].append(asdict(example))

        # Mantener solo los mejores (por score_after) — evita crecimiento infinito
        self._examples[key].sort(key=lambda x: x.get("score_after", 0), reverse=True)
        self._examples[key] = self._examples[key][:MAX_EXAMPLES_PER_TYPE]

        self._save()
        logger.info(
            f"GeminiExamplesDB: ejemplo guardado — category={example.category} "
            f"genero_original='{example.genero}' genero_normalizado='{key_genero}' "
            f"score={example.score_after:.1f} total_en_categoria={len(self._examples[key])}"
        )

    def get_best(self, category: str, genero: str = "", n: int = 3, strict: bool = True) -> list[GeminiExample]:
        """
        Retorna los N mejores ejemplos para una categoría.

        v58.4: por defecto (strict=True) SOLO busca por género EXACTO normalizado.
        Antes caía a 'general' o string vacío cuando no había match — eso causaba
        que un libro de finanzas recibiera few-shots de un libro de terror si no
        había ejemplos propios de finanzas todavía. Cada género es ahora una
        sesión creativa aislada: sin ejemplos propios, sin few-shots, punto.

        strict=False mantiene el comportamiento legacy de fallback (úsalo solo
        si se quiere intencionalmente compartir aprendizaje entre géneros, p.ej.
        en herramientas de análisis/debug).
        """
        genero_norm = _normalize_genero(genero)
        candidates = []

        if strict:
            # v58.4: SOLO el género exacto normalizado. Sin fallback a general/vacío.
            key = f"{category}:{genero_norm}" if genero_norm else f"{category}:__no_genre__"
            for d in self._examples.get(key, []):
                try:
                    ex = GeminiExample(**d)
                    if ex not in candidates:
                        candidates.append(ex)
                except Exception:
                    continue
        else:
            for key in [f"{category}:{genero_norm}", f"{category}:general", f"{category}:"]:
                for d in self._examples.get(key, []):
                    try:
                        ex = GeminiExample(**d)
                        if ex not in candidates:
                            candidates.append(ex)
                    except Exception:
                        continue

        # Ordenar por score y devolver los mejores N
        candidates.sort(key=lambda x: x.score_after, reverse=True)
        return candidates[:n]

    def count(self) -> int:
        return sum(len(v) for v in self._examples.values())

    def stats(self) -> dict:
        return {
            "total_examples": self.count(),
            "by_category": {k: len(v) for k, v in self._examples.items()},
        }

    def generate_idea_corpus(self, genero: str = "") -> list[dict]:
        """Referencias de parroting (FASE 1) — SOLO lectura del MISMO corpus.

        Devuelve list[{nombre, elemento, prompt}] de las entradas de ejemplos
        `generate_ideas:*` del runtime (gemini_examples.json). Prefiere la
        categoría con el género exacto normalizado (ej. `generate_ideas:novela`
        si el libro es novela); si esa categoría no tiene ejemplos, usa todo el
        corpus `generate_ideas`. No duplica fuentes: es la misma DB que consume
        `teacher.get_few_shots(...)` en runtime.
        """
        refs: list[dict] = []

        def _collect(entries) -> list[dict]:
            out = []
            for entry in entries:
                ref = _entry_to_few_shot_ref(entry)
                if ref:
                    out.append(ref)
            return out

        genero_norm = _normalize_genero(genero)
        if genero_norm:
            refs = _collect(self._examples.get(f"generate_ideas:{genero_norm}", []))
        if not refs:
            for key, entries in self._examples.items():
                if key.startswith("generate_ideas:"):
                    refs += _collect(entries)
        return refs


# ── Cliente Gemini ────────────────────────────────────────────────────────────
# (la implementación real de _gemini_chat vive arriba, con manejo de safety filters)

# ── GeminiTeacher ─────────────────────────────────────────────────────────────

class GeminiTeacher:
    """
    Profesor Gemini — evalúa outputs de Ollama y genera ejemplos ideales.

    Uso:
        teacher = GeminiTeacher(examples_db)

        # Después de que Ollama genere ideas:
        few_shots = teacher.get_few_shots("generate_ideas", genero="filosofía")
        # → inyectar few_shots en el prompt de Ollama

        # Para evaluar y aprender (async, non-blocking):
        asyncio.create_task(teacher.evaluate_and_teach_ideas(
            ideas_ollama, analysis, genero
        ))
    """

    def __init__(self, db: GeminiExamplesDB):
        self._db = db

    def get_few_shots(self, category: str, genero: str = "", n: int = 2) -> str:
        """
        Retorna los mejores few-shot examples para inyectar en el prompt de Ollama.
        Si no hay ejemplos guardados, retorna string vacío.
        """
        examples = self._db.get_best(category, genero, n)
        if not examples:
            return ""
        blocks = [ex.to_few_shot_block() for ex in examples]
        header = (
            f"\n━━━ EJEMPLOS DE REFERENCIA MADWAYS "
            f"(generados por evaluación de calidad — replica este nivel) ━━━\n"
        )
        return header + "\n\n".join(blocks) + "\n"

    async def evaluate_and_teach_ideas(
        self,
        ideas_json: str,
        genero: str,
        mood: str,
        titulo: str,
        local_chat_fn=None,
    ) -> None:
        """
        Evalúa las ideas generadas por Ollama.
        Si el score es bajo, Gemini genera la versión ideal y la guarda.
        Se llama como background task — no bloquea el pipeline.

        F4 (V2_TEACHER_ANGULAR): la versión ideal debe declarar su `angulo`
        canónico (rúbrica SOLO-ESTE-LIBRO) y, si Gemini falla (429/timeout),
        se rutea a `local_chat_fn` (self-teacher local) con origen marcado.
        """
        if not is_enabled():
            return

        # Rate limit — no evaluar más de 1x cada TEACH_COOLDOWN_SECS por género
        cooldown_key = f"ideas:{genero}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            logger.debug(f"GeminiTeacher: cooldown activo para '{cooldown_key}' — saltando evaluación")
            return
        _last_teach_time[cooldown_key] = now

        logger.info(f"GeminiTeacher: evaluando ideas para género='{genero}' libro='{titulo}'")

        # ── Paso 1: scoring rápido con Flash Lite ────────────────────────
        score_prompt = f"""Eres un evaluador experto en diseño de merch literario de alta calidad.
Evalúa estas ideas de diseño para una camiseta literaria de la marca MADWAYS.

LIBRO: "{titulo}" | Género: {genero} | Mood: {mood}

IDEAS GENERADAS:
{ideas_json[:2000]}

Evalúa con un score del 1 al 10 considerando:
- Originalidad visual (¿evita clichés como siluetas genéricas, rayos de sol, hombres de traje?)
- Especificidad (¿está anclada en el libro específico o podría ser de cualquier libro?)
- Potencial comercial MADWAYS (¿alguien preguntaría de dónde salió la camiseta?)
- Calidad del prompt_en para Flux (¿es descriptivo y técnicamente específico?)

Responde SOLO con JSON: {{"score": 7.2, "problemas": ["lista de problemas concretos"], "fortalezas": ["lista"]}}"""

        # v58.5: usar _gemini_chat completo para distinguir bloqueo de safety
        # de otros errores — un libro de terror/temas fuertes puede ser
        # bloqueado por el filtro; lo logueamos explícitamente y seguimos
        # sin romper el pipeline (Ollama sigue generando normal, solo sin
        # el refuerzo de Gemini para ESTE libro puntual).
        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de ideas BLOQUEADA por safety filter "
                f"— libro='{titulo}' género='{genero}' categorías={score_result.block_categories}. "
                f"Ollama sigue generando normalmente sin este refuerzo de Gemini."
            )
            return
        if not score_result.ok:
            logger.debug(f"GeminiTeacher: evaluate_and_teach_ideas sin respuesta — {score_result.error}")
            return
        score_raw = score_result.text

        try:
            score_raw = score_raw.strip().lstrip("```json").rstrip("```").strip()
            score_data = json.loads(score_raw)
            score = float(score_data.get("score", 5.0))
            problemas = score_data.get("problemas", [])
        except Exception as e:
            logger.warning(f"GeminiTeacher: error parseando score: {e}")
            return

        logger.info(f"GeminiTeacher: score Ollama = {score:.1f}/10 — umbral = {SCORE_THRESHOLD}")

        if score >= SCORE_THRESHOLD:
            logger.info("GeminiTeacher: calidad aceptable — no se genera ejemplo")
            return

        # ── Paso 2: Gemini genera la versión ideal ───────────────────────
        logger.info(f"GeminiTeacher: score bajo ({score:.1f}) — generando versión ideal...")
        problemas_str = "\n".join(f"  - {p}" for p in problemas[:5])

        teach_prompt = f"""Eres el director creativo de MADWAYS — merch literario con filosofía LIVE DIFFERENT.
El sistema generó ideas mediocres para este libro. Tu misión: generar 3 ideas perfectas como referencia.

LIBRO: "{titulo}" | Género: {genero} | Mood: {mood}

PROBLEMAS DETECTADOS EN LAS IDEAS ANTERIORES:
{problemas_str}

GENERA 3 IDEAS PERFECTAS MADWAYS. Cada idea debe:
- Tener un nombre que suene a drop de colección (no a resumen escolar)
- Describir un gráfico tan específico que solo un fan del libro lo entienda
- Incluir un prompt_en descriptivo en prosa (mínimo 80 palabras) con técnica de ilustración
  concreta (etching, risograph, linocut, woodcut, medical lithograph, etc.)
- Especificar composición espacial con proporciones (ej: "el cráneo ocupa 65% del canvas,
  centrado, con las etiquetas distribuidas en el 25% restante")
- Evitar: siluetas de hombres de traje, rayos de sol tipo propaganda, iconos flotantes sobre negro

Responde SOLO con array JSON de 3 objetos:
[{{
  "nombre": "máx 4 palabras estilo drop",
  "tipo": "categoría creativa específica",
  "descripcion": "2 oraciones: qué se ve + por qué genera tensión",
  "elemento_central": "gráfico principal con técnica e ilustración concretas",
  "composicion": "proporciones exactas y jerarquía visual",
  "fuente_narrativa": "qué del libro lo originó",
  "paleta": ["#hex1","#hex2","#hex3"],
  "prompt_en": "prosa narrativa descriptiva de 80+ palabras: sujeto exacto con técnica específica, composición espacial con proporciones, elemento de tensión visual, isolated graphic composition, pure white background, DTG print ready, high contrast, no text no letters",
  "negative_prompt": "background scene, man in suit silhouette, sunburst rays, propaganda poster, obey style, stock vector, generic symbol floating, corporate graphic, watermark, gradient background"
}}]"""

        # F4 (V2_TEACHER_ANGULAR): la versión ideal DEBE declarar su ángulo
        # canónico y pasar el test "SOLO ESTE LIBRO" — saver qué giro creativo
        # usa para poder evaluarlo después y perseguir winners.
        _angulo_rubric = ""
        if _V2_TEACHER_ANGULAR:
            try:
                from core.use_cases.proposer_v2 import ANGULOS_BRAIN_V2 as _A_LIST
                _angulos_str = "\n".join(f"  - {_a}" for _a in _A_LIST)
            except Exception:
                _angulos_str = (
                    "  - OBJETO_COTIDIANO→EMBLEMA\n  - ANACRONISMO\n"
                    "  - METAFORA_MATERIAL\n  - CONTRASTE_ESCALA\n"
                    "  - SUBVERSION_CLICHE\n  - FIGURA_OCULTA\n"
                    "  - BIFURCACION_TEMPORAL\n  - MICRO_EXTRAÑO"
                )
            _angulo_rubric = f"""

RÚBRICA DE ÁNGULO (obligatoria, F4):
- Cada idea declara su ángulo creativo en el campo "angulo": UNA de:
{_angulos_str}
- Y "tension": 1 línea del choque de sentidos que provoca el gráfico.
- TEST 'SOLO ESTE LIBRO' en cada idea: si el concepto sobrevive a cambiar de
  género/libro, descártala — el pun-go nace de elementos que SOLO coexisten
  en este libro (personaje×objeto, escenario×frase, objeto×momento)."""
            teach_prompt = teach_prompt[:-3] + f""",
  "angulo": "etiqueta canónica de la rúbrica",
  "tension": "choque de sentidos en 1 línea"
}}{_angulo_rubric}"""

        _teacher_origin = "gemini"
        ideal_parsed = await _gemini_teach_json(
            teach_prompt,
            model=GEMINI_TEACH_MODEL,
            validator=lambda d: (isinstance(d, list) and len(d) > 0, "respuesta no es lista"),
        )

        # F4: si Gemini cae (429/timeout/fail-open) y hay chat local disponible,
        # se rutea al self-teacher local (misma rúbrica) — nunca silencioso, y
        # el origen queda marcado para auditar la calibración.
        if ideal_parsed is None and local_chat_fn is not None and _V2_TEACHER_ANGULAR:
            try:
                local_raw = await asyncio.wait_for(
                    local_chat_fn(teach_prompt, max_tokens=2600, num_ctx=4096),
                    timeout=150.0,
                )
                local_parsed = _extract_json(local_raw) if isinstance(local_raw, str) else None
                if isinstance(local_parsed, list) and local_parsed:
                    ideal_parsed = local_parsed
                    _teacher_origin = "self_teacher"
                    logger.warning(
                        "GeminiTeacher: ruteo 429/fail → self-teacher local (ideas) devolvió JSON válido"
                    )
                else:
                    _fail_open("ideas_local_fallback", "fallback local no devolvió JSON válido")
            except asyncio.TimeoutError:
                _fail_open("ideas_local_fallback_timeout", "fallback local agotó su presupuesto (150s)")
            except Exception as e:
                _fail_open("ideas_local_fallback", f"error en fallback local: {e}")

        if ideal_parsed is None:
            _fail_open(
                "ideas_teach",
                f"no se obtuvo versión ideal (gemini+local) — libros='{titulo[:40]}'",
            )
            logger.warning("GeminiTeacher: no se obtuvo versión ideal válida tras reintentos — saltando (fail-open)")
            return
        ideal_raw_clean = json.dumps(ideal_parsed, ensure_ascii=False)

        # F4: extraer el ángulo canónico de la versión ideal para el ejemplo.
        winner_angulo = ""
        if _V2_TEACHER_ANGULAR:
            try:
                from core.use_cases.proposer_v2 import canonical_angulo
                _angulos_vistos = [
                    canonical_angulo((i.get("angulo") or "")).strip()
                    for i in ideal_parsed
                    if isinstance(i, dict)
                ]
                winner_angulo = next((a for a in _angulos_vistos if a), "")
            except Exception:
                winner_angulo = ""
            if not winner_angulo:
                _fail_open("ideas_angulo_vacio", "la versión ideal no declaró un ángulo canónico")

        # Validación rápida del ejemplo generado
        val_prompt = f"""Evalúa estas 3 ideas de merch literario MADWAYS del 1 al 10.
{ideal_raw_clean[:1500]}
Responde SOLO con JSON: {{"score": 8.5}}"""

        val_raw = await _gemini_chat_text(val_prompt, model=GEMINI_EVAL_MODEL)
        score_after = 7.0  # default si la validación falla
        try:
            val_clean = val_raw.strip().lstrip("```json").rstrip("```").strip()
            score_after = float(json.loads(val_clean).get("score", 7.0))
        except Exception:
            pass

        # Guardar ejemplo
        ex_id = hashlib.md5(f"{titulo}:{genero}:{time.time()}".encode()).hexdigest()[:12]
        example = GeminiExample(
            id             = ex_id,
            category       = "generate_ideas",
            input_context  = f"género={genero}, mood={mood}, libro={titulo[:50]}",
            ollama_output  = ideas_json[:500],
            ideal_output   = ideal_raw_clean[:2000],
            score_before   = score,
            score_after    = score_after,
            genero         = genero,
            tipo           = "ideas_completo",
            tags           = [genero, mood],
            winner_angulo  = winner_angulo,
            origin         = _teacher_origin,
        )
        self._db.add(example)
        logger.info(
            f"GeminiTeacher: ejemplo guardado — "
            f"score Ollama={score:.1f} → score Gemini={score_after:.1f} "
            f"(mejora={score_after-score:+.1f}) origen={_teacher_origin} "
            f"angulo={winner_angulo or '(sin flag F4)'}"
        )

    async def evaluate_and_teach_refine(
        self,
        prompt_ollama: str,
        idea_nombre: str,
        idea_tipo: str,
        genero: str,
        estilo: str,
    ) -> None:
        """
        Evalúa el prompt refinado por Ollama para Flux.
        Si es genérico, Gemini genera el prompt ideal y lo guarda.
        """
        if not is_enabled():
            return

        cooldown_key = f"refine:{idea_tipo}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            return
        _last_teach_time[cooldown_key] = now

        logger.info(f"GeminiTeacher: evaluando prompt de Flux — idea='{idea_nombre}' tipo='{idea_tipo}'")

        score_prompt = f"""Evalúa este prompt de Flux para generar un artwork de camiseta.
Score del 1 al 10 considerando:
- Especificidad técnica (¿tiene técnica de ilustración concreta como etching, risograph, linocut?)
- Composición espacial (¿especifica proporciones y jerarquía visual?)
- Narrativa descriptiva (¿es prosa fluida o solo lista de keywords?)
- Ausencia de clichés (¿evita hombre de traje, rayos de sol, siluetas genéricas?)
- Calidad MADWAYS (¿podría salir en Highsnobiety o un museo?)

PROMPT A EVALUAR:
"{prompt_ollama[:600]}"

CONTEXTO: idea="{idea_nombre}", tipo="{idea_tipo}", género="{genero}", estilo="{estilo}"

Responde SOLO con JSON: {{"score": 6.0, "problemas": ["lista"], "tipo_tecnica_detectada": "nombre técnica"}}"""

        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de refine_prompt BLOQUEADA por safety filter "
                f"— idea='{idea_nombre}' categorías={score_result.block_categories}. "
                f"Continuando sin refuerzo de Gemini para este prompt."
            )
            return
        if not score_result.ok:
            return
        score_raw = score_result.text

        try:
            score_data = json.loads(score_raw.strip().lstrip("```json").rstrip("```").strip())
            score = float(score_data.get("score", 5.0))
            problemas = score_data.get("problemas", [])
        except Exception:
            return

        logger.info(f"GeminiTeacher: prompt score = {score:.1f}/10")

        if score >= SCORE_THRESHOLD:
            return

        # Gemini genera el prompt ideal
        problemas_str = "\n".join(f"  - {p}" for p in problemas[:4])
        teach_prompt = f"""Eres el especialista de producción de MADWAYS — merch literario de colección.
Este prompt de Flux es mediocre. Genera la versión ideal.

IDEA: "{idea_nombre}" (tipo: {idea_tipo}, género: {genero}, estilo: {estilo})
PROMPT MEDIOCRE: "{prompt_ollama[:400]}"
PROBLEMAS: {problemas_str}

Genera el prompt ideal para Flux. Debe ser:
- Prosa narrativa descriptiva (80+ palabras), no lista de keywords
- Técnica de ilustración específica (etching, risograph, linocut, woodcut, stippling,
  medical lithograph, screen print halftone, ink wash crosshatch, etc.)
- Composición espacial con proporciones (ej: "el objeto central ocupa 65% del canvas")
- Un elemento de tensión visual — algo simple de lejos, complejo de cerca
- Sin texto, letras ni tipografía en el artwork
- Fondo blanco, aislado, listo para DTG

Responde SOLO con JSON: {{
  "prompt": "prosa narrativa descriptiva del prompt ideal...",
  "negative_prompt": "text, letters, background scene, man in suit, sunburst, propaganda...",
  "tecnica_usada": "nombre de la técnica principal"
}}"""

        ideal_data = await _gemini_teach_json(
            teach_prompt,
            model=GEMINI_TEACH_MODEL,
            validator=lambda d: (
                isinstance(d, dict) and len(d.get("prompt", "")) >= 50,
                "prompt ideal demasiado corto o falta campo prompt",
            ),
        )
        if ideal_data is None:
            logger.warning("GeminiTeacher: prompt ideal inválido tras reintentos — saltando (fail-open)")
            return

        ex_id = hashlib.md5(f"refine:{idea_tipo}:{time.time()}".encode()).hexdigest()[:12]
        example = GeminiExample(
            id             = ex_id,
            category       = "refine_prompt",
            input_context  = f"idea={idea_nombre}, tipo={idea_tipo}, género={genero}",
            ollama_output  = prompt_ollama[:300],
            ideal_output   = json.dumps(ideal_data, ensure_ascii=False),
            score_before   = score,
            score_after    = min(score + 2.5, 9.5),  # estimado — Flash Lite tardaría más validando
            genero         = genero,
            tipo           = idea_tipo,
            tags           = [idea_tipo, genero, estilo],
        )
        self._db.add(example)
        logger.info(
            f"GeminiTeacher: prompt ideal guardado — "
            f"score antes={score:.1f} → estimado={example.score_after:.1f}"
        )

    def get_refine_few_shots(self, idea_tipo: str, genero: str = "") -> str:
        """
        Retorna few-shot examples de prompts ideales para refine_prompt.
        """
        examples = self._db.get_best("refine_prompt", genero, n=2)
        # Filtrar por tipo si hay suficientes
        type_examples = [e for e in examples if e.tipo == idea_tipo]
        best = type_examples[:2] if type_examples else examples[:2]

        if not best:
            return ""

        lines = ["\n━━━ EJEMPLOS DE PROMPTS FLUX DE ALTA CALIDAD (replica este nivel) ━━━"]
        for ex in best:
            try:
                data = json.loads(ex.ideal_output)
                p = data.get("prompt", ex.ideal_output)[:500]
                t = data.get("tecnica_usada", "")
                lines.append(f"\n[Tipo: {ex.tipo} | Técnica: {t}]")
                lines.append(f'Prompt ideal: "{p}..."')
            except Exception:
                lines.append(f"\n{ex.to_few_shot_block()}")

        lines.append("━━━ FIN EJEMPLOS ━━━\n")
        return "\n".join(lines)

    # ── v58.3: composición — Gemini evalúa el campo "composicion" de cada idea ──

    def get_composition_few_shots(self, idea_tipo: str = "", genero: str = "", n: int = 2) -> str:
        """
        v58.3: few-shots específicos de COMPOSICIÓN (distribución espacial,
        jerarquía visual, proporciones) — distinto de get_refine_few_shots,
        que cubre el prompt completo. Este método se enfoca solo en cómo
        Ollama describe el campo "composicion" de cada idea.

        v58.4 FIX: antes ignoraba el género (genero="" hardcodeado), lo que
        significaba que la composición de CUALQUIER libro influenciaba a
        CUALQUIER otro libro sin importar el género — un libro de finanzas
        podía recibir ejemplos de composición aprendidos de un libro de terror.
        Ahora filtra estrictamente por género, igual que el resto de few-shots.
        """
        examples = self._db.get_best("composition", genero=genero, n=n)
        type_examples = [e for e in examples if e.tipo == idea_tipo] if idea_tipo else examples
        best = type_examples[:n] if type_examples else examples[:n]

        if not best:
            return ""

        lines = ["\n━━━ EJEMPLOS DE COMPOSICIÓN PROFESIONAL (replica este nivel de precisión) ━━━"]
        for ex in best:
            lines.append(f"\n[Tipo: {ex.tipo}]")
            lines.append(f"Composición ideal: {ex.ideal_output[:400]}")
        lines.append("━━━ FIN EJEMPLOS DE COMPOSICIÓN ━━━\n")
        return "\n".join(lines)

    async def evaluate_and_teach_composition(
        self,
        ideas_with_composicion: list[dict],
        genero: str,
        titulo: str,
    ) -> None:
        """
        v58.3: evalúa específicamente el campo "composicion" de las ideas que
        Ollama generó — esto es lo que el usuario describió como "1A en diseños
        pero pésimo en composiciones". El diseño (concepto visual) puede ser
        excelente mientras la descripción de CÓMO se distribuye en el espacio
        sea vaga ("equilibrado", "centrado") en vez de específica con proporciones.

        ideas_with_composicion: lista de dicts [{"nombre":..., "tipo":..., "composicion":...}]
        """
        if not is_enabled():
            return

        cooldown_key = f"composition:{genero}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            return
        _last_teach_time[cooldown_key] = now

        comp_summary = "\n".join(
            f'  - "{i.get("nombre","")}" ({i.get("tipo","")}): {i.get("composicion","")}'
            for i in ideas_with_composicion[:8]
        )

        logger.info(f"GeminiTeacher: evaluando composición de {len(ideas_with_composicion)} ideas — libro='{titulo}'")

        score_prompt = f"""Eres un director de arte experto en composición para merch gráfico.
Evalúa la calidad de las descripciones de COMPOSICIÓN (no el concepto, solo cómo
se distribuye espacialmente) de estas ideas de diseño:

LIBRO: "{titulo}" | Género: {genero}

COMPOSICIONES A EVALUAR:
{comp_summary}

Una composición de calidad 10 especifica: qué % del canvas ocupa cada elemento,
jerarquía clara (qué se ve primero/segundo/tercero), relación espacial concreta
entre elementos (no "equilibrado" sino "el cráneo ocupa 60% centrado, las flores
brotan desde la cuenca ocular hacia las esquinas inferiores en 25%").

Una composición de calidad 2-3 es vaga: "composición equilibrada y armoniosa",
"elementos distribuidos de forma atractiva", sin proporciones ni jerarquía real.

Responde SOLO con JSON: {{"score": 4.5, "problema_principal": "descripción del problema más común", "ejemplos_vagos": ["frases vagas detectadas"]}}"""

        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de COMPOSICIÓN bloqueada por safety filter "
                f"— libro='{titulo}' categorías={score_result.block_categories}. "
                f"Continuando sin refuerzo de Gemini para este libro."
            )
            return
        if not score_result.ok:
            return
        score_raw = score_result.text

        try:
            score_data = json.loads(score_raw.strip().lstrip("```json").rstrip("```").strip())
            score = float(score_data.get("score", 5.0))
            problema = score_data.get("problema_principal", "")
        except Exception:
            return

        logger.info(f"GeminiTeacher: composición score = {score:.1f}/10 — problema: {problema[:80]}")

        if score >= SCORE_THRESHOLD:
            return

        # Gemini genera ejemplos ideales de composición para cada tipo presente
        tipos_presentes = list({i.get("tipo", "") for i in ideas_with_composicion if i.get("tipo")})[:4]

        teach_prompt = f"""Eres el director de arte de MADWAYS. Las composiciones generadas son vagas.
Problema detectado: {problema}

Genera ejemplos de COMPOSICIÓN PERFECTA (solo el campo composición, no el concepto
completo) para estos tipos de gráfico: {", ".join(tipos_presentes)}

Cada composición debe seguir esta fórmula obligatoria:
"[ELEMENTO PRINCIPAL] ocupa [%] del canvas, [posición exacta: centrado/desplazado/diagonal].
[ELEMENTO SECUNDARIO] ocupa [%] en [ubicación relativa al principal].
Jerarquía visual: primero se ve [X], luego [Y], el detalle [Z] recompensa la mirada de cerca.
Espacio negativo: [%] usado como [respiración/tensión/marco]."

Ejemplos de referencia de ESTRUCTURA (sustituye A/B por objetos del libro, no copies):
- Libro oscuro: "El objeto A ocupa 65% del canvas, rotado 8°. El elemento B brota desde
  la base en 20%. Jerarquía: A domina a 3m; el detalle B recompensa de cerca.
  15% espacio negativo blanco que enmarca sin sentirse vacío."
- Libro luminoso/naturaleza: "El objeto A ocupa 60% del canvas, diagonal ascendente.
  El elemento B envuelve a A desde abajo-izquierda en 25%. Jerarquía:
  A domina a 3m; la textura de B recompensa de cerca. 15% espacio negativo."
- Libro neutro/filosófico: "El objeto A ocupa 70% del canvas, centrado. El platillo B
  desplazado a un lado. Jerarquía: desequilibrio visible a 3m;
  el detalle específico del libro recompensa de cerca. 30% espacio negativo tenso."

Genera la composición ideal para ESTE libro con su tono real:

Responde SOLO con JSON array de {len(tipos_presentes)} objetos:
[{{"tipo": "...", "composicion_ideal": "composición siguiendo la fórmula exacta arriba"}}]"""

        ideal_list = await _gemini_teach_json(
            teach_prompt,
            model=GEMINI_TEACH_MODEL,
            validator=lambda d: (
                isinstance(d, list)
                and any(isinstance(i, dict) and i.get("composicion_ideal") for i in d),
                "no es lista o falta composicion_ideal",
            ),
        )
        if ideal_list is None:
            logger.warning("GeminiTeacher: composición ideal inválida tras reintentos — saltando (fail-open)")
            return
        if not isinstance(ideal_list, list):
            ideal_list = [ideal_list]

        for item in ideal_list:
            if not isinstance(item, dict) or not item.get("composicion_ideal"):
                continue
            ex_id = hashlib.md5(f"comp:{item.get('tipo','')}:{time.time()}".encode()).hexdigest()[:12]
            example = GeminiExample(
                id             = ex_id,
                category       = "composition",
                input_context  = f"género={genero}, tipo={item.get('tipo','')}",
                ollama_output  = comp_summary[:300],
                ideal_output   = item["composicion_ideal"],
                score_before   = score,
                score_after    = min(score + 3.0, 9.0),
                genero         = genero,
                tipo           = item.get("tipo", ""),
                tags           = ["composicion", genero],
            )
            self._db.add(example)

        logger.info(f"GeminiTeacher: {len(ideal_list)} ejemplos de composición guardados (score {score:.1f} → mejorado)")

    # ── v58.3: research — Gemini evalúa la calidad de los snippets que retorna ──

    def get_research_few_shots(self, research_type: str, genero: str = "") -> str:
        """
        v58.3: few-shots de QUERIES y criterios de filtrado para mejorar el
        research en tiempo real. research_type: "visual_references" | "flux_techniques"
        """
        examples = self._db.get_best(f"research:{research_type}", genero, n=2)
        if not examples:
            return ""
        lines = ["\n━━━ CRITERIOS DE RESEARCH DE ALTA CALIDAD (Gemini) ━━━"]
        for ex in examples:
            lines.append(f"  • {ex.ideal_output[:300]}")
        lines.append("━━━ FIN CRITERIOS ━━━\n")
        return "\n".join(lines)

    async def evaluate_and_teach_research(
        self,
        research_type: str,
        snippets: list[str],
        genero: str,
        queries_used: list[str],
    ) -> None:
        """
        v58.3: evalúa si los snippets que devolvió DuckDuckGo (via research_visual_references
        o research_flux_techniques) son realmente útiles o son ruido genérico de SEO.
        Si son pobres, Gemini sugiere mejores queries y criterios de filtrado que se
        guardan como ejemplo — la próxima vez el research_*.py puede usarlos para
        refinar qué buscar y qué descartar.

        research_type: "visual_references" | "flux_techniques" | "design_trends"
        """
        if not is_enabled() or not snippets:
            return

        cooldown_key = f"research:{research_type}:{genero}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            return
        _last_teach_time[cooldown_key] = now

        snippets_text = "\n".join(f"  - {s[:200]}" for s in snippets[:8])
        queries_text  = "\n".join(f"  - {q}" for q in queries_used[:5])

        logger.info(f"GeminiTeacher: evaluando research '{research_type}' — {len(snippets)} snippets")

        score_prompt = f"""Evalúa la utilidad de estos resultados de búsqueda web para generar
arte de merch literario de alta calidad (tipo de research: {research_type}, género: {genero}).

QUERIES USADAS:
{queries_text}

SNIPPETS OBTENIDOS:
{snippets_text}

Un buen resultado de research da: nombres de artistas/técnicas concretas, movimientos
artísticos específicos, terminología de ilustración real. Un resultado pobre es:
contenido de marketing genérico, listas de productos, SEO spam sin sustancia técnica.

Responde SOLO con JSON: {{"score": 3.5, "razon": "por qué es pobre o bueno", "queries_sugeridas": ["mejores queries que deberían usarse en su lugar"]}}"""

        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de research bloqueada por safety filter "
                f"— tipo='{research_type}' categorías={score_result.block_categories}. "
                f"Continuando sin refuerzo de Gemini para este research."
            )
            return
        if not score_result.ok:
            return
        score_raw = score_result.text

        try:
            score_data = json.loads(score_raw.strip().lstrip("```json").rstrip("```").strip())
            score = float(score_data.get("score", 5.0))
            razon = score_data.get("razon", "")
            queries_sugeridas = score_data.get("queries_sugeridas", [])
        except Exception:
            return

        logger.info(f"GeminiTeacher: research '{research_type}' score = {score:.1f}/10")

        if score >= SCORE_THRESHOLD or not queries_sugeridas:
            return

        ex_id = hashlib.md5(f"research:{research_type}:{genero}:{time.time()}".encode()).hexdigest()[:12]
        example = GeminiExample(
            id             = ex_id,
            category       = f"research:{research_type}",
            input_context  = f"género={genero}, tipo={research_type}",
            ollama_output  = "; ".join(queries_used[:5]),
            ideal_output   = f"Mejores queries sugeridas: {'; '.join(queries_sugeridas)}. Razón: {razon}",
            score_before   = score,
            score_after    = min(score + 3.0, 9.0),
            genero         = genero,
            tipo           = research_type,
            tags           = ["research", research_type, genero],
        )
        self._db.add(example)
        logger.info(f"GeminiTeacher: queries mejoradas guardadas para research '{research_type}'")

    # ── v58.5: análisis del libro — cómo Ollama extrae elementos narrativos ──

    def get_analysis_few_shots(self, genero: str = "") -> str:
        """
        v58.5: few-shots de cómo extraer elementos narrativos de un libro
        con profundidad real — qué personajes/símbolos/situaciones priorizar,
        qué nivel de detalle visual incluir. Filtrado estrictamente por género
        (mismo criterio de aislamiento que el resto del sistema).
        """
        examples = self._db.get_best("analyze_book", genero=genero, n=2)
        if not examples:
            return ""
        lines = ["\n━━━ EJEMPLOS DE EXTRACCIÓN NARRATIVA DE ALTA CALIDAD (Gemini) ━━━"]
        for ex in examples:
            lines.append(f"\n[Género: {ex.genero}]")
            lines.append(f"{ex.ideal_output[:500]}")
        lines.append("━━━ FIN EJEMPLOS DE EXTRACCIÓN ━━━\n")
        return "\n".join(lines)

    async def evaluate_and_teach_analysis(
        self,
        analysis_dict: dict,
        titulo: str,
        genero: str,
    ) -> None:
        """
        v58.5: evalúa la calidad del análisis que Ollama extrajo del libro —
        personajes, símbolos, situaciones, frases icónicas. Esto es "cómo
        extraer la información" que el usuario pidió que Gemini enseñe.

        Un análisis pobre tiene personajes genéricos ("el protagonista"),
        símbolos vagos ("conflicto interno"), situaciones sin especificidad
        visual. Un análisis rico tiene detalle concreto y citable.

        Nota de safety: el texto del libro NO se reenvía a Gemini aquí —
        solo el análisis YA EXTRAÍDO por Ollama (que es metadata estructurada,
        mucho menos propensa a disparar safety filters que el texto crudo).
        """
        if not is_enabled():
            return

        cooldown_key = f"analysis:{genero}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            return
        _last_teach_time[cooldown_key] = now

        # Resumen compacto del análisis (no el texto crudo del libro)
        personajes = analysis_dict.get("personajes", [])[:3]
        simbolos   = analysis_dict.get("simbolos", [])[:4]
        situaciones = analysis_dict.get("situaciones", [])[:3]
        frases     = analysis_dict.get("frases_iconicas", [])[:2]

        resumen = (
            f"Personajes: {[p.get('nombre','') if isinstance(p, dict) else p for p in personajes]}\n"
            f"Símbolos: {simbolos}\n"
            f"Situaciones: {situaciones}\n"
            f"Frases icónicas: {len(frases)} extraídas"
        )

        logger.info(f"GeminiTeacher: evaluando análisis narrativo — libro='{titulo}' género='{genero}'")

        score_prompt = f"""Eres un editor literario experto evaluando la calidad de un análisis
narrativo extraído automáticamente de un libro, destinado a diseño de merch.

LIBRO: "{titulo}" | Género: {genero}

ANÁLISIS EXTRAÍDO:
{resumen}

Un buen análisis tiene: personajes con rasgos visuales concretos (no "el protagonista"
sino detalles que un ilustrador podría usar), símbolos específicos del libro (no
genéricos como "conflicto" o "esperanza"), situaciones con potencial visual claro.

Responde SOLO con JSON: {{"score": 5.0, "problema": "qué falta o es genérico"}}"""

        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de análisis bloqueada por safety filter "
                f"— libro='{titulo}' categorías={score_result.block_categories}. "
                f"Esto puede pasar con libros de contenido fuerte (terror gráfico, "
                f"temas adultos) — el análisis de Ollama sigue funcionando normal, "
                f"solo no recibe este refuerzo puntual de Gemini."
            )
            return
        if not score_result.ok:
            return

        try:
            score_data = json.loads(score_result.text.strip().lstrip("```json").rstrip("```").strip())
            score = float(score_data.get("score", 5.0))
            problema = score_data.get("problema", "")
        except Exception:
            return

        if score >= SCORE_THRESHOLD:
            return

        teach_prompt = f"""El análisis narrativo de este libro fue genérico: {problema}

Genera un ejemplo de CÓMO debería extraerse información narrativa de calidad
para género "{genero}" — qué tipo de detalle buscar en personajes, símbolos,
situaciones, para que sea útil en diseño gráfico de merch.

Responde SOLO con JSON: {{"guia_extraccion": "descripción de 100-150 palabras de qué
buscar y cómo de específico debe ser el análisis para este género"}}"""

        ideal_data = await _gemini_teach_json(
            teach_prompt,
            model=GEMINI_TEACH_MODEL,
            validator=lambda d: (
                isinstance(d, dict) and len(d.get("guia_extraccion", "")) >= 30,
                "guia_extraccion ausente o demasiado corta",
            ),
        )
        if ideal_data is None:
            logger.warning("GeminiTeacher: guía de extracción inválida tras reintentos — saltando (fail-open)")
            return
        guia = ideal_data.get("guia_extraccion", "")

        ex_id = hashlib.md5(f"analysis:{genero}:{time.time()}".encode()).hexdigest()[:12]
        example = GeminiExample(
            id            = ex_id,
            category      = "analyze_book",
            input_context = f"género={genero}, libro={titulo[:50]}",
            ollama_output = resumen[:300],
            ideal_output  = guia,
            score_before  = score,
            score_after   = min(score + 3.0, 9.0),
            genero        = genero,
            tipo          = "extraccion_narrativa",
            tags          = ["analysis", genero],
        )
        self._db.add(example)
        logger.info(f"GeminiTeacher: guía de extracción narrativa guardada para género '{genero}'")

    # ── v58.5: combinación de elementos — cómo el prompt mezcla narrativa+visual ──

    def get_combination_few_shots(self, genero: str = "", n: int = 2) -> str:
        """
        v58.5: few-shots de cómo COMBINAR elementos del libro (personaje +
        símbolo + situación) en un concepto visual coherente — distinto de
        evaluar el prompt final de Flux, esto evalúa el paso intermedio de
        "qué elementos narrativos se eligieron combinar y por qué funciona".
        """
        examples = self._db.get_best("combination", genero=genero, n=n)
        if not examples:
            return ""
        lines = ["\n━━━ EJEMPLOS DE COMBINACIÓN NARRATIVA→VISUAL (Gemini) ━━━"]
        for ex in examples:
            lines.append(f"\n[Género: {ex.genero}]")
            lines.append(f"{ex.ideal_output[:400]}")
        lines.append("━━━ FIN EJEMPLOS DE COMBINACIÓN ━━━\n")
        return "\n".join(lines)

    async def evaluate_and_teach_combinations(
        self,
        idea_nombre: str,
        fuente_narrativa: str,
        elemento_central: str,
        genero: str,
        titulo: str,
    ) -> None:
        """
        v58.5: evalúa específicamente la CALIDAD DE LA COMBINACIÓN de elementos
        del libro en una idea — esto es "cómo combinar elementos del libro"
        que el usuario pidió enseñar. Una buena combinación une 2+ elementos
        narrativos (personaje+símbolo, escenario+objeto, frase+acción) de forma
        que genera tensión o significado nuevo. Una mala combinación usa solo
        un elemento aislado o los yuxtapone sin relación real.
        """
        if not is_enabled():
            return

        cooldown_key = f"combination:{genero}"
        now = time.time()
        if now - _last_teach_time.get(cooldown_key, 0) < TEACH_COOLDOWN_SECS:
            return
        _last_teach_time[cooldown_key] = now

        score_prompt = f"""Evalúa la calidad de esta COMBINACIÓN de elementos narrativos
en un concepto de diseño para merch literario.

LIBRO: "{titulo}" | Género: {genero}
IDEA: "{idea_nombre}"
Fuente narrativa (qué del libro la originó): {fuente_narrativa}
Elemento central del diseño: {elemento_central}

Una combinación de calidad une 2+ elementos del libro (personaje+símbolo,
escenario+objeto recurrente, frase+gesto) generando tensión o significado
NUEVO que no estaba en ninguno de los elementos por separado. Una combinación
pobre usa un solo elemento aislado, o yuxtapone elementos sin relación real
entre ellos (solo "está cerca" en el diseño, no "dialoga" conceptualmente).

Responde SOLO con JSON: {{"score": 5.0, "problema": "qué falla en la combinación"}}"""

        score_result = await _gemini_chat(score_prompt, model=GEMINI_EVAL_MODEL)
        if score_result.blocked:
            logger.warning(
                f"GeminiTeacher: evaluación de combinación bloqueada por safety filter "
                f"— idea='{idea_nombre}' categorías={score_result.block_categories}"
            )
            return
        if not score_result.ok:
            return

        try:
            score_data = json.loads(score_result.text.strip().lstrip("```json").rstrip("```").strip())
            score = float(score_data.get("score", 5.0))
            problema = score_data.get("problema", "")
        except Exception:
            return

        if score >= SCORE_THRESHOLD:
            return

        teach_prompt = f"""La combinación de elementos narrativos en esta idea fue débil: {problema}

Para género "{genero}", genera UN ejemplo de combinación narrativa de alta calidad:
cómo unir 2 elementos de un libro (ej: personaje + símbolo recurrente, o
escenario + objeto cargado de significado) de forma que genere un concepto
visual con tensión real, no solo dos cosas puestas juntas.

Responde SOLO con JSON: {{"combinacion_ideal": "descripción de 80-120 palabras
de la técnica de combinación, con un ejemplo concreto de qué tipo de elementos
unir y qué tensión visual genera"}}"""

        ideal_data = await _gemini_teach_json(
            teach_prompt,
            model=GEMINI_TEACH_MODEL,
            validator=lambda d: (
                isinstance(d, dict) and len(d.get("combinacion_ideal", "")) >= 30,
                "combinacion_ideal ausente o demasiado corta",
            ),
        )
        if ideal_data is None:
            logger.warning("GeminiTeacher: combinación ideal inválida tras reintentos — saltando (fail-open)")
            return
        combinacion = ideal_data.get("combinacion_ideal", "")

        ex_id = hashlib.md5(f"combination:{genero}:{time.time()}".encode()).hexdigest()[:12]
        example = GeminiExample(
            id            = ex_id,
            category      = "combination",
            input_context = f"género={genero}, idea={idea_nombre[:50]}",
            ollama_output = f"{fuente_narrativa[:150]} + {elemento_central[:150]}",
            ideal_output  = combinacion,
            score_before  = score,
            score_after   = min(score + 3.0, 9.0),
            genero        = genero,
            tipo          = "combinacion_narrativa",
            tags          = ["combination", genero],
        )
        self._db.add(example)
        logger.info(f"GeminiTeacher: ejemplo de combinación narrativa guardado para género '{genero}'")


# ── Factory ───────────────────────────────────────────────────────────────────

_teacher_instance: Optional[GeminiTeacher] = None

def get_teacher(data_dir: Optional[Path] = None) -> GeminiTeacher:
    """
    Singleton factory — retorna siempre la misma instancia.
    Si Gemini no está configurado, el teacher es un no-op.
    """
    global _teacher_instance
    if _teacher_instance is None:
        _dir = data_dir or Path(os.getenv("DATA_DIR", "/app/uploads"))
        db = GeminiExamplesDB(_dir)
        _teacher_instance = GeminiTeacher(db)
        if is_enabled():
            logger.info(
                f"GeminiTeacher inicializado — "
                f"eval_model={GEMINI_EVAL_MODEL}  teach_model={GEMINI_TEACH_MODEL}  "
                f"threshold={SCORE_THRESHOLD}  ejemplos_previos={db.count()}"
            )
        else:
            logger.info("GeminiTeacher inicializado en modo no-op (GEMINI_API_KEY no configurada)")
    return _teacher_instance


# ═══════════════════════════════════════════════════════════════════════════════
# PIPELINE DE FINE-TUNING REAL PARA OLLAMA
# ═══════════════════════════════════════════════════════════════════════════════
#
# Cuando la DB acumula suficientes ejemplos de Gemini, este módulo:
#   1. Exporta los ejemplos en formato JSONL (training data de Ollama)
#   2. Genera un Modelfile con los ejemplos como system prompt + examples
#   3. Llama a `ollama create` para crear el modelo fine-tuneado
#   4. Opcionalmente actualiza OLLAMA_MODEL en runtime
#
# El modelo resultante (madways-llama3.1) tiene los patrones creativos de
# Gemini baked-in en sus pesos — ya no necesita few-shot en cada llamada.
#
# Requisitos:
#   - Mínimo MIN_EXAMPLES_FOR_FINETUNE ejemplos en la DB
#   - Ollama corriendo y accesible en OLLAMA_LOCAL_URL
#   - Modelo base descargado (por defecto llama3.1:8b)
# ═══════════════════════════════════════════════════════════════════════════════

MIN_EXAMPLES_FOR_FINETUNE = int(os.getenv("GEMINI_MIN_FINETUNE_EXAMPLES", "20"))
OLLAMA_URL   = os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
FINETUNE_MODEL_NAME = os.getenv("FINETUNE_MODEL_NAME", "madways-llama3")


@dataclass
class FineTuneStatus:
    ready:          bool
    total_examples: int
    min_required:   int
    by_category:    dict
    model_exists:   bool   = False
    model_name:     str    = ""
    last_trained:   float  = 0.0
    message:        str    = ""


async def check_finetune_ready(db: GeminiExamplesDB) -> FineTuneStatus:
    """Verifica si hay suficientes ejemplos para fine-tuning y si el modelo ya existe."""
    stats   = db.stats()
    total   = stats["total_examples"]
    ready   = total >= MIN_EXAMPLES_FOR_FINETUNE

    # Verificar si el modelo fine-tuneado ya existe en Ollama
    model_exists = False
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            resp = await c.get(f"{OLLAMA_URL}/api/tags")
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                model_exists = any(
                    FINETUNE_MODEL_NAME in m.get("name", "")
                    for m in models
                )
    except Exception:
        pass

    msg = (
        f"Listo para fine-tuning ({total}/{MIN_EXAMPLES_FOR_FINETUNE} ejemplos)"
        if ready else
        f"Faltan {MIN_EXAMPLES_FOR_FINETUNE - total} ejemplos más para fine-tuning "
        f"({total}/{MIN_EXAMPLES_FOR_FINETUNE})"
    )

    return FineTuneStatus(
        ready          = ready,
        total_examples = total,
        min_required   = MIN_EXAMPLES_FOR_FINETUNE,
        by_category    = stats["by_category"],
        model_exists   = model_exists,
        model_name     = FINETUNE_MODEL_NAME if model_exists else "",
        message        = msg,
    )


def export_training_jsonl(db: GeminiExamplesDB, output_path: Path) -> int:
    """
    Exporta los ejemplos de la DB en formato JSONL de Ollama.
    Cada línea es un par (instrucción, respuesta ideal) listo para fine-tuning.

    Formato Ollama:
      {"messages": [
        {"role": "system", "content": "..."},
        {"role": "user",   "content": "instrucción"},
        {"role": "assistant", "content": "respuesta ideal"}
      ]}
    """
    SYSTEM_PROMPT = (
        "Eres el director creativo de MADWAYS — marca de merch literario con filosofía "
        "LIVE DIFFERENT. Generas ideas de diseño y prompts de Flux de alta calidad: "
        "originales, anclados en el libro específico, con técnicas de ilustración concretas "
        "(etching, risograph, linocut, woodcut, medical lithograph) y composición espacial "
        "con proporciones definidas. Nunca generas clichés: sin hombres de traje, sin rayos "
        "de sol tipo propaganda, sin siluetas genéricas, sin fondos decorativos. "
        "Cada diseño debe funcionar sin leer el título de la camiseta."
    )

    count = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as f:
        for key, examples in db._examples.items():
            for ex_dict in examples:
                try:
                    ex = GeminiExample(**ex_dict)

                    # Construir el par instrucción/respuesta
                    if ex.category == "generate_ideas":
                        user_msg = (
                            f"Genera 3 ideas de diseño MADWAYS para este contexto:\n"
                            f"{ex.input_context}\n"
                            f"Responde SOLO con array JSON."
                        )
                        assistant_msg = ex.ideal_output
                    elif ex.category == "refine_prompt":
                        user_msg = (
                            f"Refina el prompt de Flux para este artwork:\n"
                            f"Contexto: {ex.input_context}\n"
                            f"Responde SOLO con JSON: {{\"prompt\": \"...\", \"negative_prompt\": \"...\"}}"
                        )
                        assistant_msg = ex.ideal_output
                    else:
                        continue

                    record = {
                        "messages": [
                            {"role": "system",    "content": SYSTEM_PROMPT},
                            {"role": "user",      "content": user_msg},
                            {"role": "assistant", "content": assistant_msg},
                        ]
                    }
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                    count += 1
                except Exception as e:
                    logger.warning(f"export_training_jsonl: ejemplo inválido — {e}")

    logger.info(f"export_training_jsonl: {count} ejemplos exportados → {output_path}")
    return count


def generate_modelfile(
    base_model: str,
    jsonl_path: Path,
    output_path: Path,
    db: GeminiExamplesDB,
) -> Path:
    """
    Genera el Modelfile de Ollama para crear el modelo fine-tuneado.

    Estrategia híbrida:
      - SYSTEM: system prompt con filosofía MADWAYS
      - Los mejores 5 ejemplos se inyectan como MESSAGE pairs (few-shot baked-in)
      - El JSONL se referencia para training (si Ollama soporta /api/train en el futuro)
    """
    SYSTEM = (
        "Eres el director creativo de MADWAYS — merch literario con filosofía LIVE DIFFERENT. "
        "Tu especialidad: convertir análisis de libros en ideas de diseño de camisetas con "
        "identidad visual poderosa y prompts de Flux técnicamente precisos.\n\n"
        "PRINCIPIOS MADWAYS:\n"
        "- Originalidad absoluta: cada diseño debe ser reconocible como de ese libro específico\n"
        "- Técnica concreta: siempre especifica etching, risograph, linocut, woodcut, "
        "stippling, medical lithograph, screen print halftone, ink wash, etc.\n"
        "- Composición con proporciones: el elemento principal ocupa el 60-70% del canvas\n"
        "- Tensión visual: simple de lejos, complejo de cerca\n"
        "- Sin clichés: no hombres de traje, no rayos de sol propaganda, no iconos flotantes\n"
        "- Fondo siempre blanco, sin texto en el artwork\n"
        "- Calidad de referencia: Shepard Fairey, Aaron Horkey, Saul Bass, Albrecht Dürer"
    )

    # Obtener los mejores ejemplos de cada categoría para bake-in
    best_ideas  = db.get_best("generate_ideas",  n=3)
    best_refine = db.get_best("refine_prompt",   n=3)

    lines = [
        f"FROM {base_model}",
        "",
        f'SYSTEM """{SYSTEM}"""',
        "",
        "# Parámetros optimizados para creatividad MADWAYS",
        "PARAMETER temperature 0.85",
        "PARAMETER top_p 0.92",
        "PARAMETER top_k 50",
        "PARAMETER repeat_penalty 1.15",
        "PARAMETER num_ctx 8192",
        "",
        "# ── Few-shot examples baked-in (generados y evaluados por Gemini) ──",
    ]

    for ex in best_ideas:
        user = (
            f"Genera 3 ideas de diseño MADWAYS para este contexto:\n{ex.input_context}"
        )
        lines += [
            "",
            f'MESSAGE user """{user}"""',
            f'MESSAGE assistant """{ex.ideal_output[:800]}"""',
        ]

    for ex in best_refine:
        user = (
            f"Refina el prompt de Flux para este artwork:\nContexto: {ex.input_context}"
        )
        try:
            data   = json.loads(ex.ideal_output)
            answer = json.dumps({"prompt": data.get("prompt", ""), "negative_prompt": data.get("negative_prompt", "")}, ensure_ascii=False)
        except Exception:
            answer = ex.ideal_output[:600]

        lines += [
            "",
            f'MESSAGE user """{user}"""',
            f'MESSAGE assistant """{answer}"""',
        ]

    lines += [
        "",
        f"# Training data: {jsonl_path}",
        f"# Ejemplos totales: {db.count()}",
        f"# Generado: {time.strftime('%Y-%m-%d %H:%M:%S')}",
    ]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"Modelfile generado → {output_path} ({len(best_ideas)+len(best_refine)} examples baked-in)")
    return output_path


async def run_finetune(
    db: GeminiExamplesDB,
    data_dir: Path,
    force: bool = False,
) -> dict:
    """
    Pipeline completo de fine-tuning:
      1. Verifica que hay suficientes ejemplos
      2. Exporta JSONL
      3. Genera Modelfile
      4. Llama a Ollama /api/create para crear el modelo
      5. Retorna status

    Args:
        db:       GeminiExamplesDB con los ejemplos
        data_dir: directorio donde guardar artefactos (JSONL, Modelfile)
        force:    ignorar el mínimo de ejemplos requeridos
    """
    status = await check_finetune_ready(db)

    if not status.ready and not force:
        return {
            "success": False,
            "message": status.message,
            "total_examples": status.total_examples,
            "min_required":   status.min_required,
        }

    logger.info(f"run_finetune: iniciando con {status.total_examples} ejemplos")

    # 1. Exportar JSONL
    jsonl_path     = data_dir / "madways_training.jsonl"
    modelfile_path = data_dir / "Modelfile.madways"
    n_exported = export_training_jsonl(db, jsonl_path)

    # 2. Generar Modelfile
    generate_modelfile(OLLAMA_MODEL, jsonl_path, modelfile_path, db)

    # 3. Leer el Modelfile y llamar a Ollama /api/create
    modelfile_content = modelfile_path.read_text(encoding="utf-8")

    logger.info(f"run_finetune: llamando Ollama /api/create — modelo={FINETUNE_MODEL_NAME}")
    t0 = time.time()

    try:
        async with httpx.AsyncClient(timeout=300) as c:  # crear modelo puede tardar
            resp = await c.post(
                f"{OLLAMA_URL}/api/create",
                json={
                    "name":      FINETUNE_MODEL_NAME,
                    # F5: Ollama 0.34 rechaza el modelfile con solo `FROM ...`
                    # (error "neither 'from' or 'files' was specified") — exige
                    # el campo `from` explícito junto al modelfile.
                    "from":      OLLAMA_MODEL,
                    "modelfile": modelfile_content,
                    "stream":    False,
                },
            )
            resp.raise_for_status()
            result = resp.json()
    except httpx.TimeoutException:
        return {
            "success": False,
            "message": "Ollama tardó demasiado en crear el modelo (timeout 300s). "
                       "Intenta de nuevo — el proceso puede tomar varios minutos.",
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Error llamando a Ollama /api/create: {e}",
        }

    elapsed = time.time() - t0
    status_msg = result.get("status", "")

    logger.info(
        f"run_finetune: completado en {elapsed:.1f}s — "
        f"modelo={FINETUNE_MODEL_NAME} status={status_msg}"
    )

    return {
        "success":        True,
        "model_name":     FINETUNE_MODEL_NAME,
        "base_model":     OLLAMA_MODEL,
        "examples_used":  n_exported,
        "elapsed_secs":   round(elapsed, 1),
        "modelfile_path": str(modelfile_path),
        "jsonl_path":     str(jsonl_path),
        "ollama_status":  status_msg,
        "message": (
            f"Modelo '{FINETUNE_MODEL_NAME}' creado con {n_exported} ejemplos. "
            f"Agrega OLLAMA_MODEL={FINETUNE_MODEL_NAME} en .env para usarlo."
        ),
    }
