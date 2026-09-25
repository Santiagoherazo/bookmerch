"""
BookMerch Technical Brain — Cerebro Técnico v1
=================================================================
Ingiere documentación técnica de diseño y producción de moda
(manuales de estampado DTG/DTF, serigrafía, Pantone y gestión del
color, construcción de prendas, tipografía mínima, patrones) y la
convierte en conocimiento accionable que refina la generación de
ideas y los prompts de Flux.

Es el complemento del "cerebro creativo" (análisis literario,
web-research, NarrativeMatrix, Gemini Teacher): mientras aquel decide
QUÉ contar, este decide QUÉ SE PUEDE PRODUCIR BIEN.

Flujo:
  1. El usuario sube un PDF/TXT por API → `extract_doc_text` (+pypdf)
  2. `analyze_technical_doc` (Ollama) extrae reglas estructuradas
  3. `TechnicalDocsDB` persiste el conocimiento en
     uploads/technical_docs/index.json (mirror de StyleLearnerDB)
  4. Antes de generate_ideas / refine_prompt se matchea el contexto
     (libro o idea) contra los documentos y se inyecta una
     "DIRECTIVA TÉCNICA" que obliga a ideas/prompts producibles.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Optional

import httpx

log = logging.getLogger(__name__)

# ── Categorías de documentos técnicos (vocabulario controlado) ─────────────

TECH_DOC_CATEGORIES = {
    "printing":   "Técnicas de estampado (DTG, DTF, serigrafía, sublimación, foil…)",
    "garment":    "Prendas y telas (construcción, sustrato, tallas, tejidos)",
    "color":      "Color y gestión (Pantone, CMYK/RGB, contraste sobre tela, tinta blanca)",
    "typography": "Tipografía y legibilidad (tamaño mínimo de texto, puntos, mm)",
    "pattern":    "Patrones y texturas (repetidos, halftone, vineteado)",
    "production": "Producción y archivos (registro, bleed, resolución, vectores, costos)",
    "general":    "General / manual mix",
}

# Diccionario de keywords por categoría para el matching determinista.
# Cada documento se indexa contra estos tokens; el contexto (libro/idea)
# se tokeniza igual y se detecta solape. No depende de un LLM en runtime.
_CATEGORY_KEYWORDS = {
    "printing": [
        "estamp", "serigraf", "dtg", "dtf", "sublim", "impresi", "print",
        "tinta", "ink", "screen", "screenprint", "film", "transfer", "foil",
        "flock", "puff", "printhead", "squash", "fondo blanco", "plastisol",
        "waterbase", "discharge", "direct print",
    ],
    "garment": [
        "prenda", "tela", "tejido", "fabric", "algod", "cotton", "poliest",
        "polyester", "bambu", "sweatshirt", "hoodie", "camiseta", "tshirt",
        "corte", "costura", "talla", "size", "manga", "cuello", "sustrato",
        "substrate", "composicion de tela", "peso", "grosor", "blend",
    ],
    "color": [
        "pantone", "color", "cmyk", "rgb", "hex", "perfil", "icc", "gestion",
        "color management", "contraste", "fondo", "tinta blanca", "white ink",
        "luminosidad", "luminance", "cobertura de color", "color gamut",
    ],
    "typography": [
        "tipograf", "typography", "fuente", "font", "legibilidad",
        "legibility", "cuerpo minimo", "tamano minimo", "texto", "point size",
        "mm", "min text", "lettering",
    ],
    "pattern": [
        "patron", "pattern", "repeat", "vineteado", "halftone", "textura",
        "texture", "motivo", "repetido", "tramado", "dither", "seamless",
    ],
    "production": [
        "produccion", "production", "costo", "cost", "molde", "registration",
        "registro", "margen", "bleed", "espejado", "mirror", "archivo",
        "vector", "resolucion", "resolution", "dpi", "ppi", "artwork",
        "raster", "formato", "capa", "rasterizado",
    ],
}

# Categorías permitidas para una regla extraída dentro de un documento.
RULE_CATEGORIES = {
    "ink_coverage",    # cobertura de tinta / capas
    "min_text_size",   # tamaño mínimo de texto legible
    "fabric_color",    # tramas de color sobre telas
    "print_method",    # método de impresión y su idoneidad/limitación
    "registration",    # registro, alineación, sangrado mismatches
    "substrate",       # tipo de prenda/sustrato
    "composition",     # cómo compone un gráfico técnicamente viable
    "durability",      # lavados, descamación, durabilidad
    "cost",            # límites económicos de producción
    "general",         # regla general no clasificada
}

# ── Extracción de texto desde archivo ───────────────────────────────────────

ALLOWED_DOC_SUFFIXES = {".pdf", ".txt", ".md", ".markdown"}
# v73.7 — límite de subida configurable por env (default 200 MiB).
# MAX_DOC_BYTES se expresa en bytes: si falta o está vacío usa 200 MiB;
# un valor positivo fija el límite y 0 lo desactiva.
_raw_max_doc_bytes = os.getenv("MAX_DOC_BYTES", "").strip()
MAX_DOC_BYTES = int(_raw_max_doc_bytes or (200 * 1024 * 1024))
if MAX_DOC_BYTES < 0:
    raise ValueError("MAX_DOC_BYTES debe ser 0 o un entero positivo")
# v73.5 — El tope tiene que caber en num_ctx (ver _ANALYZE_NUM_CTX). Antes eran
# 48.000 chars contra num_ctx=8192 (~24k chars de capacidad real): Ollama
# truncaba el prompt y se perdía el schema, que va AL FINAL del user_prompt.
# El modelo respondía "no puedo extraer información de este documento sin un
# formato específico" → sin JSON → el doc quedaba 'failed'. Medido 2026-09-25
# con Print & Pattern (305 págs, 60k chars extraídos).
MAX_ANALYZE_CHARS = 18_000
# ~18k chars ≈ 5.5k tokens + system (561) + schema (816) ≈ 6.9k tokens: deja
# holgura dentro del contexto y preserva la instrucción del schema.
_ANALYZE_NUM_CTX = 16_384
# El JSON del schema (summary + rules[] + 5 listas) no entra en 2048 tokens con
# este modelo: se cortaba a mitad de estructura y json.loads fallaba aunque el
# modelo obedeciera. Medido: 3 reglas extraídas con 4096.
_ANALYZE_NUM_PREDICT = 4096

def extract_doc_text(data: bytes, filename: str) -> str:
    """Extrae texto plano de un PDF (pypdf) o TXT/MD (utf-8)."""
    suffix = (Path(filename or "").suffix or "").lower()
    if suffix not in ALLOWED_DOC_SUFFIXES:
        raise ValueError(
            f"Extensión '{suffix or '(sin extensión)'}' no soportada "
            f"(solo {', '.join(sorted(ALLOWED_DOC_SUFFIXES))})"
        )
    if not data:
        raise ValueError("El archivo está vacío")
    if MAX_DOC_BYTES > 0 and len(data) > MAX_DOC_BYTES:
        raise ValueError(f"El archivo excede el límite de {MAX_DOC_BYTES // (1024*1024)} MB")

    if suffix == ".pdf":
        from io import BytesIO
        from pypdf import PdfReader
        try:
            reader = PdfReader(BytesIO(data))
            parts: list[str] = []
            for page in reader.pages:
                try:
                    t = page.extract_text() or ""
                except Exception:
                    t = ""
                if t.strip():
                    parts.append(t.strip())
            text = "\n\n".join(parts)
        except Exception as e:
            raise ValueError(f"PDF inválido o corrupto: {e}")
        if not text.strip():
            raise ValueError("El PDF no tiene texto extraíble (¿está escaneado?)")
    else:
        # TXT / MD — probar utf-8 estricto y degradar a latin-1
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")

    return _sample_text(text, MAX_ANALYZE_CHARS)


def _sample_text(text: str, max_chars: int) -> str:
    """Si el texto es muy largo, conserva inicio + final (que suele tener
    conclusiones/reglas clave) en vez de truncar ciegamente."""
    if len(text) <= max_chars:
        return text
    head = text[: int(max_chars * 0.6)]
    tail = text[-int(max_chars * 0.4):]
    return head + "\n\n[…] (texto intermedio omitido por longitud) …\n\n" + tail


# ── Base de datos persistente ───────────────────────────────────────────────

_BASIC_DOC_FIELDS = {"id", "title", "source_filename", "category", "size_bytes",
                     "status", "extraction_error", "summary", "created_at"}


class TechnicalDocsDB:
    """
    Almacena documentos técnicos y su conocimiento extraído en
    `DATA_DIR/technical_docs/index.json` + archivos fuente bajo
    `DATA_DIR/technical_docs/<doc_id>/<source_filename>`.

    Usa el patrón read-modify-write de StyleLearnerDB para sobrevivir a
    los 2 uvicorn workers (el backend corre con --workers 2 y cada worker
    tiene su propia copia en memoria).
    """

    def __init__(self, data_dir: Path):
        self._dir = data_dir / "technical_docs"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._dir / "index.json"
        self._index = self._load_index()

    def _load_index(self) -> dict:
        if self._index_path.exists():
            try:
                return json.loads(self._index_path.read_text())
            except Exception as e:
                log.warning(f"TechnicalDocsDB: index.json corrupto ({e}) — empezando vacío")
        return {}

    def _save_index(self):
        # v73.5 — self._index es la única fuente de verdad. Antes se mergeaba
        # con el disco ({**disk, **self._index}), lo que resucitaba en cada save
        # los docs que delete_doc acababa de borrar: el borrado se desvanecía y
        # el doc volvía al listado. technical_docs sólo lo escribe el proceso
        # del backend (un único escritor), así que el merge no protecía nada.
        self._index_path.write_text(json.dumps(self._index, ensure_ascii=False, indent=2))

    def _doc_dir(self, doc_id: str) -> Path:
        d = self._dir / doc_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ── escritura ────────────────────────────────────────────────────────
    def save_doc(self, doc: dict) -> str:
        doc_id = doc.get("id") or uuid.uuid4().hex[:8]
        record = {
            "id":               doc_id,
            "title":            str(doc.get("title", "")).strip() or "Documento técnico",
            "source_filename":  doc.get("source_filename", ""),
            "category":         doc.get("category", "general"),
            "size_bytes":       doc.get("size_bytes", 0),
            "status":           doc.get("status", "extracted"),
            "extraction_error": doc.get("extraction_error", ""),
            "summary":          doc.get("summary", ""),
            "knowledge":        doc.get("knowledge", {}),
            "content_hash":     doc.get("content_hash", ""),
            "created_at":       doc.get("created_at") or datetime.datetime.now().isoformat(),
        }
        # v73.5 — read-modify-write contra disco: si no, este worker pisaría
        # en index.json lo que el otro worker haya escrito/subido hace un
        # segundo (subir y borrar en paralelo se losing cada vez).
        self._index = self._fresh()
        self._index[doc_id] = record
        self._save_index()
        return doc_id

    def save_source(self, doc_id: str, filename: str, data: bytes) -> Path:
        safe_name = Path(filename or "doc").name  # eliminar cualquier path
        p = self._doc_dir(doc_id) / safe_name
        p.write_bytes(data)
        return p

    # ── lectura ───────────────────────────────────────────────────────────
    # v73.5 — el backend corre con `uvicorn --workers 2`, así que hay DOS
    # procesos con su propia instancia de esta clase. Con el índice cacheado en
    # self._index, un borrado hecho en el worker A no llegaba al B: la misma
    # consulta GET devolvía 1 doc y después 3, según el worker que atendiera.
    # Por eso toda operación parte de disco (read-modify-write). El archivo es
    # un JSON diminuto y el volumen es bajo, así que no compensa cachearlo.
    def _fresh(self) -> dict:
        self._index = self._load_index()
        return self._index

    def list_docs(self) -> list[dict]:
        return list(self._fresh().values())

    def get_doc(self, doc_id: str) -> dict | None:
        return self._fresh().get(doc_id)

    def get_doc_by_hash(self, content_hash: str) -> dict | None:
        """Devuelve el primer documento con ese content_hash (para dedup de
        subidas: evita re-analizar el mismo archivo dos veces)."""
        if not content_hash:
            return None
        # v73.5 — _fresh(): el dedup por hash se usa en cada subida, y con dos
        # workers la copia en memoria hacía que un doc subido por el worker A
        # fuera invisible al worker B → se re-analizaba el mismo archivo.
        for doc in self._fresh().values():
            if doc.get("content_hash") == content_hash:
                return doc
        return None

    def count(self) -> int:
        return len(self._fresh())

    def source_path(self, doc_id: str) -> Path | None:
        doc = self.get_doc(doc_id)
        if not doc or not doc.get("source_filename"):
            return None
        p = self._doc_dir(doc_id) / Path(doc["source_filename"]).name
        return p if p.exists() else None

    # ── borrado ───────────────────────────────────────────────────────────
    def delete_doc(self, doc_id: str) -> bool:
        # v73.5 — igual que save_doc: relee antes de borrar, o el worker podría
        # responder 404 por un doc que existe en disco pero no en su copia.
        self._index = self._fresh()
        if doc_id not in self._index:
            return False
        del self._index[doc_id]
        self._save_index()
        try:
            import shutil
            shutil.rmtree(self._dir / doc_id, ignore_errors=True)
        except Exception:
            pass
        return True


# ── Análisis del documento con Ollama ───────────────────────────────────────

_ANALYSIS_SYSTEM = (
    "Eres un director técnico de producción de merch y moda, experto en "
    "estampado (DTG, DTF, serigrafía, sublimación), color y tintas (Pantone, "
    "CMYK/RGB, tinta blanca sobre telas oscuras), prendas y telas, y "
    "legibilidad tipográfica impresa. Recibes fragmentos de documentación "
    "técnica (manuales, cursos, guías). Debes extraer SOLO el conocimiento "
    "ACCIONABLE que un diseñador pueda aplicar para que un gráfico salga bien "
    "en producción: reglas concretas, límites numéricos, prohibiciones y "
    "recomendaciones. Responde SOLO con JSON válido, sin markdown, sin texto extra."
)

# v73.5 — Límites explícitos en el schema. Sin ellos el modelo se enrolla
# inventando reglas hasta que el output se corta a mitad de estructura
# (medido: JSON inválido en el char 15.609 → el doc quedaba 'failed'). Los
# enums también van como lista real, no como "a|b|c": el modelo copiaba el
# string literal entero como valor ("categoria": "printing|garment|…").
_ANALYSIS_SCHEMA = (
    '{"summary": "resumen de 1-2 frases de qué cubre el documento", '
    '"categoria": "una de: printing, garment, color, typography, pattern, production, general", '
    '"main_topics": ["máximo 3 temas"], '
    '"print_methods": ["máximo 3 métodos de impresión"], '
    '"rules": [MÁXIMO 5 objetos: '
    '{"category": "una de: ink_coverage, min_text_size, fabric_color, print_method, registration, substrate, composition, durability, cost, general", '
    '"rule": "regla concreta y accionable, 1 frase", "rationale": "por qué, 1 frase", '
    '"applies_to": "a qué método/prenda aplica"}], '
    '"production_notes": ["máximo 3 notas, 1 frase cada una"], '
    '"palette_rules": ["máximo 3 reglas de color"], '
    '"typography_rules": ["máximo 3 reglas tipográficas"], '
    '"prohibitions": ["máximo 3 prohibiciones"]}'
)


async def analyze_technical_doc(
    text: str,
    title: str,
    ollama_url: str | None = None,
) -> dict | None:
    """
    Envía el texto extraído a Ollama y devuelve el conocimiento estructurado.
    Devuelve None si el LLM no responde JSON válido (el documento se marca
    como 'failed').
    """
    url = ollama_url or os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434")
    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    user_prompt = (
        f"Documento técnico: {title}\n\n"
        f"Texto del documento (puede estar truncado):\n\n{text[:MAX_ANALYZE_CHARS]}\n\n"
        f"Extrae el conocimiento accionable y responde SOLO con este JSON (sin markdown, "
        f"sin texto antes ni después):\n{_ANALYSIS_SCHEMA}\n"
        f"IMPORTANTE: respeta los máximos del esquema (5 reglas, 3 por lista) y elige UN valor "
        f"exacto de cada enum, no la lista de opciones. Si el documento no es técnico, devuelve "
        f"resumen y topics y deja las listas vacías."
    )

    try:
        async with httpx.AsyncClient(timeout=180.0) as c:
            resp = await c.post(
                f"{url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": _ANALYSIS_SYSTEM},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "options": {"temperature": 0.2, "num_ctx": _ANALYZE_NUM_CTX,
                            "num_predict": _ANALYZE_NUM_PREDICT},
                },
            )
            if resp.status_code != 200:
                log.warning(f"analyze_technical_doc: HTTP {resp.status_code} — {resp.text[:200]}")
                return None
            raw = resp.json()["message"]["content"]
    except Exception as e:
        log.warning(f"analyze_technical_doc: excepción ({type(e).__name__}): {e}")
        return None

    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        log.warning("analyze_technical_doc: respuesta sin JSON parseable")
        return None
    try:
        data = json.loads(m.group())
    except Exception as e:
        log.warning(f"analyze_technical_doc: JSON inválido ({e}) — raw(200): {raw[:200]}")
        return None

    if not isinstance(data, dict):
        return None

    data["summary"] = str(data.get("summary", "") or "")[:500]
    data["categoria"] = data.get("categoria", "general")
    if data["categoria"] not in TECH_DOC_CATEGORIES:
        data["categoria"] = "general"
    data.setdefault("main_topics", [])
    data.setdefault("print_methods", [])
    data["production_notes"] = data.get("production_notes", []) or []
    data["palette_rules"] = data.get("palette_rules", []) or []
    data["typography_rules"] = data.get("typography_rules", []) or []
    data["prohibitions"] = data.get("prohibitions", []) or []

    # Normalizar reglas: solo listas de dicts con campos de texto
    rules = []
    for r in data.get("rules", []) or []:
        if not isinstance(r, dict):
            continue
        category = str(r.get("category", "general"))
        if category not in RULE_CATEGORIES:
            category = "general"
        rule = str(r.get("rule", "") or "").strip()
        if not rule:
            continue
        rules.append({
            "category":   category,
            "rule":       rule[:500],
            "rationale":  str(r.get("rationale", "") or "")[:300],
            "applies_to": str(r.get("applies_to", "all") or "all")[:60],
        })
    data["rules"] = rules
    return data


# ── Matching determinista: contexto → documentos relevantes ─────────────────

def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-záéíóúñü0-9]+", str(text).lower()) if len(w) > 2}


def _doc_fingerprint(doc: dict) -> set[str]:
    """Tokens de todo el conocimiento del documento + keywords de su categoría."""
    k = doc.get("knowledge") or {}
    parts: list[str] = [
        doc.get("summary", ""),
        doc.get("category", ""),
    ]
    if isinstance(k, dict):
        parts.append(str(k.get("main_topics", "")))
        parts.append(" ".join(str(t) for t in k.get("print_methods", [])))
        for r in k.get("rules", []):
            if isinstance(r, dict):
                parts.append(f"{r.get('rule','')} {r.get('rationale','')} {r.get('applies_to','')}")
        parts.append(" ".join(str(x) for x in k.get("production_notes", [])))
        parts.append(" ".join(str(x) for x in k.get("palette_rules", [])))
        parts.append(" ".join(str(x) for x in k.get("typography_rules", [])))
        parts.append(" ".join(str(x) for x in k.get("prohibitions", [])))

    tokens = set()
    for part in parts:
        tokens |= _tokenize(part)

    category_kw = set()
    for kw in _CATEGORY_KEYWORDS.get(doc.get("category", ""), []):
        category_kw |= _tokenize(kw)
    return tokens | category_kw


def _score_context(context_tokens: set[str], docs: list[dict]) -> list[dict]:
    """Escora cada documento contra el contexto (solape determinista)."""
    scored = []
    for doc in docs:
        fp = _doc_fingerprint(doc)
        overlap = context_tokens & fp
        k = doc.get("knowledge") or {}

        # bonus si la categoría del rule aparece en el contexto
        rule_cats = {r.get("category", "") for r in k.get("rules", []) if isinstance(r, dict)}
        cat_tokens = set()
        for rc in rule_cats:
            cat_tokens |= _tokenize(rc)

        score = len(overlap) * 1.0
        if cat_tokens & context_tokens:
            score += 3.0

        # matched topics (los más legibles para el motivo)
        topics = [t for t in (k.get("main_topics") or []) if isinstance(t, str)]
        matched = []
        for t in topics:
            if _tokenize(t) & context_tokens:
                matched.append(t)
            if len(matched) >= 4:
                break
        if not matched:
            for t in _CATEGORY_KEYWORDS.get(doc.get("category", ""), []):
                if _tokenize(t) & context_tokens:
                    matched.append(t)
                    if len(matched) >= 4:
                        break

        scored.append({
            "doc": doc,
            "score": round(score, 2),
            "matched_topics": matched,
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def _strip_meta(doc: dict) -> dict:
    """Devuelve el doc sin datos de metadatos innecesarios para la respuesta."""
    return {
        "id":             doc.get("id"),
        "title":          doc.get("title"),
        "category":       doc.get("category"),
        "summary":        doc.get("summary"),
        "source_filename": doc.get("source_filename"),
        "created_at":     doc.get("created_at"),
    }


def match_docs_to_idea(
    idea: dict,
    docs: list[dict],
    garment: str = "",
    top_n: int = 3,
) -> list[dict]:
    """
    Encuentra los documentos técnicos más relevantes para una idea de diseño
    (usado antes de refine_prompt, donde ya hay prenda y concepto concreto).
    """
    if not docs:
        return []
    context = [
        idea.get("nombre", ""), idea.get("tipo", ""),
        idea.get("descripcion", ""), idea.get("elemento_central", ""),
        idea.get("composicion", ""), idea.get("prompt_en", ""),
        garment,
    ]
    tokens = set()
    for c in context:
        tokens |= _tokenize(c)
    if garment:
        tokens |= _tokenize(garment)  # la prenda pesa doble
    scored = _score_context(tokens, docs)
    scored = [s for s in scored if s["score"] >= 1.0][:top_n]

    return [
        {
            "doc_id":         s["doc"].get("id"),
            "title":          s["doc"].get("title"),
            "category":       s["doc"].get("category"),
            "score":          s["score"],
            "matched_topics": s["matched_topics"][:4],
            "doc":            _strip_meta(s["doc"]),
            "knowledge":      s["doc"].get("knowledge") or {},
        }
        for s in scored
    ]


def match_docs_to_analysis(
    analysis: dict,
    docs: list[dict],
    top_n: int = 4,
) -> list[dict]:
    """
    Encuentra documentos técnicos relevantes para un análisis de libro
    (usado antes de generate_ideas, cuando aún no hay idea ni prenda).
    """
    if not docs:
        return []
    context = [
        analysis.get("genero", ""), analysis.get("mood", ""),
        analysis.get("titulo", ""), analysis.get("estilo_narrativo", ""),
        " ".join(str(t) for t in (analysis.get("temas") or [])),
        " ".join(str(s) for s in (analysis.get("simbolos") or [])),
        " ".join(str(s) for s in (analysis.get("imagenes_iconicas") or [])),
        " ".join(str(s) for s in (analysis.get("situaciones") or [])),
        "merch ropa camiseta estampado",
    ]
    tokens = set()
    for c in context:
        tokens |= _tokenize(c)
    scored = _score_context(tokens, docs)
    scored = [s for s in scored if s["score"] >= 1.0][:top_n]

    return [
        {
            "doc_id":         s["doc"].get("id"),
            "title":          s["doc"].get("title"),
            "category":       s["doc"].get("category"),
            "score":          s["score"],
            "matched_topics": s["matched_topics"][:4],
            "doc":            _strip_meta(s["doc"]),
            "knowledge":      s["doc"].get("knowledge") or {},
        }
        for s in scored
    ]


# ── Render de la directiva técnica que se inyecta al LLM ─────────────────────

def build_technical_section(matched: list[dict], garment: str = "") -> str:
    """
    Convierte los documentos matcheados en un bloque 'DIRECTIVA TÉCNICA'
    listo para inyectar en generate_ideas o refine_prompt.
    Si `matched` está vacío devuelve "" (no hay directiva → no-op.
    """
    if not matched:
        return ""

    lines: list[str] = [
        "━━━ DIRECTIVA TÉCNICA — VIABILIDAD DE PRODUCCIÓN (cerebro técnico) ━━━",
    ]
    if garment:
        lines.append(f"Prenda/enmarcación objetivo: {garment}.")
    lines.append("Reglas extraídas de documentación real (manuales/cursos). Son RESTRICCIONES:"
                 " una idea o prompt que no cumpla estas reglas es técnicamente inviable.")

    seen_rules: set[str] = set()
    prohibited: list[str] = []
    notes: list[str] = []
    palette: list[str] = []
    typo: list[str] = []

    for entry in matched:
        m = entry
        title = m.get("title") or "doc técnico"
        lines.append(f"\n▪ Fuente: {title} (categoría: {m.get('category') or 'general'})")

        knowledge = _gather_knowledge(entry)

        for r in knowledge.get("rules", []):
            if not isinstance(r, dict):
                continue
            rule = str(r.get("rule", "")).strip()
            dedup_key = rule[:80]
            if dedup_key in seen_rules:
                continue
            seen_rules.add(dedup_key)
            rationale = str(r.get("rationale", "") or "").strip()
            applies = str(r.get("applies_to", "all") or "all").strip()
            parts = [f"- [{r.get('category','general')}] {rule}"]
            if rationale:
                parts[0] += f" — ({rationale})"
            parts[0] += f" [aplica a: {applies}]"
            lines.append(parts[0])

        for p in knowledge.get("prohibitions", []) if isinstance(knowledge.get("prohibitions"), list) else []:
            prohibited.append(str(p))
        for n in knowledge.get("production_notes", []) if isinstance(knowledge.get("production_notes"), list) else []:
            notes.append(str(n))
        for p in knowledge.get("palette_rules", []) if isinstance(knowledge.get("palette_rules"), list) else []:
            palette.append(str(p))
        for t in knowledge.get("typography_rules", []) if isinstance(knowledge.get("typography_rules"), list) else []:
            typo.append(str(t))

        matched_topics = m.get("matched_topics") or []
        if matched_topics:
            lines.append(f"  → Temas coincidentes: {', '.join(matched_topics[:4])}")

    if prohibited:
        lines.append("\nPROHIBICIONES TÉCNICAS:")
        lines.extend(f"- {p}" for p in prohibited[:8])
    if notes:
        lines.append("\nNOTAS DE PRODUCCIÓN:")
        lines.extend(f"- {n}" for n in notes[:8])
    if palette:
        lines.append("\nREGLAS DE COLOR/TINTA:")
        lines.extend(f"- {p}" for p in palette[:8])
    if typo:
        lines.append("\nREGLAS TIPOGRÁFICAS:")
        lines.extend(f"- {t}" for t in typo[:8])

    lines.append("\n→ Decisiones de diseño que contradigan estas reglas deben reformularse"
                 " para ser producibles (cubrir tinta, no exigir registros imposibles,"
                 " respetar tamaño mínimo de texto y contraste sobre la tela).")

    return "\n".join(lines)


def _gather_knowledge(entry: dict) -> dict:
    """Lee el campo knowledge que viaja en el match (doc/meta + knowledge)."""
    knowledge = entry.get("knowledge")
    if knowledge is not None:
        return knowledge if isinstance(knowledge, dict) else {}
    full = entry.get("doc_full") or entry.get("doc")
    if isinstance(full, dict) and isinstance(full.get("knowledge"), dict):
        return full["knowledge"]
    return {}


# ── Singleton helper ─────────────────────────────────────────────────────────

def get_technical_db() -> TechnicalDocsDB:
    """Instancia (cada llamada) la DB contra DATA_DIR. Ligero: solo lee el
    index.json; se usa en el worker y en los routers."""
    data_dir = Path(os.getenv("DATA_DIR", "/app/uploads"))
    return TechnicalDocsDB(data_dir)


def get_technical_section_for_idea(idea: dict, garment: str = "", top_n: int = 3) -> str:
    """Helper worker: matchea una idea contra la base técnica y devuelve la
    directiva renderizada ("" si no hay documentos)."""
    try:
        db = get_technical_db()
        matched = match_docs_to_idea(idea, db.list_docs(), garment=garment, top_n=top_n)
        return build_technical_section(matched, garment=garment)
    except Exception as e:
        log.warning(f"get_technical_section_for_idea falló (no crítico): {e}")
        return ""


def get_technical_section_for_analysis(analysis: dict, top_n: int = 4) -> str:
    """Helper worker: matchea un análisis de libro y devuelve la directiva
    técnica para la generación de ideas ("" si no hay documentos)."""
    try:
        db = get_technical_db()
        matched = match_docs_to_analysis(analysis, db.list_docs(), top_n=top_n)
        return build_technical_section(matched, garment="")
    except Exception as e:
        log.warning(f"get_technical_section_for_analysis falló (no crítico): {e}")
        return ""