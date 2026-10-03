"""
BookMerch Skills System v10
Sistema de skills para generación de diseños en tendencia y aprendizaje
de estilos desde imágenes de referencia.

Skills disponibles:
  - TrendAnalyzer: detecta tendencias actuales de streetwear/moda
  - StyleLearner: aprende de imágenes de referencia subidas por el usuario
  - CommercialDesigner: genera diseños listos para producción
  - MerchPackGenerator: crea packs completos (camiseta + hoodie + totebag)
"""

from __future__ import annotations
import asyncio, json, base64, uuid, datetime, os
from pathlib import Path
from typing import Optional
import httpx

# ── Skill Registry ─────────────────────────────────────────────────────────

SKILLS = {
    "trend_analyzer": {
        "name": "Trend Analyzer",
        "description": "Analiza tendencias actuales de streetwear, Y2K, gorpcore, dark academia, etc. y genera diseños que se venden.",
        "icon": "🔥",
    },
    "style_learner": {
        "name": "Style Learner",
        "description": "Aprende el estilo de imágenes de referencia que subas y lo aplica a nuevos diseños.",
        "icon": "🧠",
    },
    "commercial_designer": {
        "name": "Commercial Designer",
        "description": "Genera packs de diseños listos para mandar a producción: mockups, especificaciones de color, archivos de impresión.",
        "icon": "🏭",
    },
    "merch_pack": {
        "name": "Merch Pack Generator",
        "description": "Crea un pack completo (camiseta + hoodie + totebag + cap) con diseños coordinados.",
        "icon": "📦",
    },
    "kamasutra_art": {
        "name": "Erotic Art Designer",
        "description": "Diseños artísticos eróticos inspirados en el Kamasutra, arte sensual clásico y moderno.",
        "icon": "🎨",
    },
    "dark_themes": {
        "name": "Dark & Alternative",
        "description": "Diseños oscuros, góticos, heavy metal, occult, dark academia para mercado alternativo.",
        "icon": "🖤",
    },
    "pop_culture": {
        "name": "Pop Culture Remix",
        "description": "Remixes creativos de cultura pop, memes, referencias visuales virales.",
        "icon": "⚡",
    },
}

# ── Tendencias actuales de diseño ─────────────────────────────────────────

CURRENT_TRENDS = {
    "y2k_revival": {
        "label": "Y2K Revival",
        "prompt_suffix": "Y2K aesthetic, early 2000s nostalgia, chrome metallic effects, butterfly motifs, star shapes, cyber pink and silver, bubbly fonts, glossy plastic look",
        "negative_suffix": "vintage, retro, rustic, aged, grunge",
        "commercial_score": 9,
    },
    "gorpcore": {
        "label": "Gorpcore / Outdoor",
        "prompt_suffix": "gorpcore outdoor aesthetic, technical wear graphics, mountain topography lines, nature maps, earthy muted tones, utilitarian patches, REI meets streetwear",
        "negative_suffix": "glamour, luxury, urban nightlife",
        "commercial_score": 8,
    },
    "dark_academia": {
        "label": "Dark Academia",
        "prompt_suffix": "dark academia aesthetic, vintage books typography, classical art motifs, deep burgundy and forest green, quill pen ink illustrations, arcane symbols",
        "negative_suffix": "bright colors, modern tech, futuristic",
        "commercial_score": 8,
    },
    "maximalism": {
        "label": "Maximalist Collage",
        "prompt_suffix": "maximalist collage art, layered visuals, busy composition, mixed media feel, vintage magazine cutout style, bold clashing patterns, dopamine dressing",
        "negative_suffix": "minimalist, clean, simple, empty space",
        "commercial_score": 7,
    },
    "anarcho_punk": {
        "label": "Anarcho Punk",
        "prompt_suffix": "punk rock aesthetic, DIY zine style, hand-drawn rough lettering, anarchist symbols, safety pins, torn paper collage, black red white palette, protest art",
        "negative_suffix": "clean, polished, corporate, minimal",
        "commercial_score": 7,
    },
    "ethereal_coquette": {
        "label": "Ethereal Coquette",
        "prompt_suffix": "coquette aesthetic, soft romantic, bows ribbons lace, ballet core, cherry blossoms, pastel pink cream, delicate fine line illustration, feminine maximalism",
        "negative_suffix": "dark, gritty, masculine, industrial",
        "commercial_score": 8,
    },
    "hyperpop_graphic": {
        "label": "Hyperpop / Digital Glitch",
        "prompt_suffix": "hyperpop digital aesthetic, glitch art effects, neon acid colors, pixel art mixed with vector, kawaii-meets-rave, aggressive cute, JPEG compression art",
        "negative_suffix": "organic, natural, vintage, analog",
        "commercial_score": 7,
    },
    "coastal_grandmother": {
        "label": "Coastal / Nautical",
        "prompt_suffix": "coastal aesthetic, nautical line art, linen texture feel, seashells botanical print, ocean blue and sand, relaxed summer premium feel, Nantucket preppy",
        "negative_suffix": "dark, gothic, urban, streetwear",
        "commercial_score": 6,
    },
}

# ── TrendsDB: tendencias persistentes y editables en runtime ─────────────

class TrendsDB:
    """
    Almacena tendencias en un JSON persistente.
    Las tendencias built-in (CURRENT_TRENDS) se cargan como semilla
    la primera vez que no existe el archivo — nunca sobreescriben cambios del usuario.
    """

    def __init__(self, data_dir: Path):
        self._path = data_dir / "learned_styles" / "trends.json"
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db: dict = self._load()

    def _load(self) -> dict:
        if self._path.exists():
            try:
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
                # El archivo debe ser un dict {id: trend}. Si alguien lo dejó
                # como lista (o cualquier otro tipo), no reventamos con un 500
                # eterno: lo reconstruimos desde las built-in.
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
        # Primera vez (o archivo inválido): sembrar con las tendencias built-in
        seed = {k: {**v, "id": k, "builtin": True} for k, v in CURRENT_TRENDS.items()}
        self._path.write_text(json.dumps(seed, ensure_ascii=False, indent=2), encoding="utf-8")
        return seed

    def _save(self):
        self._path.write_text(json.dumps(self._db, ensure_ascii=False, indent=2), encoding="utf-8")

    def _fresh(self) -> dict:
        """Relee el archivo del disco (mismo bug que StyleLearnerDB._fresh).

        skills.py crea un TrendsDB a nivel de módulo y el backend corre con
        --workers 2, así que cada worker tiene su propia copia en memoria. Una
        tendencia creada en el worker A era invisible en el B, y `update`/
        `delete` podían pisar lo que el otro worker acababa de escribir. Todos
        los lectores y escritores pasan por acá.
        """
        self._db = self._load()
        return self._db

    def list(self) -> list:
        return sorted(self._fresh().values(), key=lambda x: x.get("commercial_score", 0), reverse=True)

    def get(self, trend_id: str) -> dict | None:
        return self._fresh().get(trend_id)

    def add(self, label: str, prompt_suffix: str, negative_suffix: str = "",
            commercial_score: int = 7, category: str = "custom",
            tags: list | None = None, trend_id: str | None = None) -> dict:
        tid = trend_id or uuid.uuid4().hex[:10]
        entry = {
            "id": tid, "label": label,
            "prompt_suffix": prompt_suffix, "negative_suffix": negative_suffix,
            "commercial_score": max(1, min(10, int(commercial_score))),
            "category": category, "tags": tags or [], "builtin": False,
            "created_at": datetime.datetime.now().isoformat(),
        }
        db = self._fresh()
        db[tid] = entry
        self._db = db
        self._save()
        return entry

    def update(self, trend_id: str, **fields) -> dict | None:
        db = self._fresh()
        self._db = db
        if trend_id not in self._db:
            return None
        protected = {"id", "builtin", "created_at"}
        for k, v in fields.items():
            if k not in protected:
                self._db[trend_id][k] = max(1, min(10, int(v))) if k == "commercial_score" else v
        self._db[trend_id]["updated_at"] = datetime.datetime.now().isoformat()
        self._save()
        return self._db[trend_id]

    def delete(self, trend_id: str) -> bool:
        if trend_id not in self._db:
            return False
        del self._db[trend_id]
        self._save()
        return True

    def reset_to_builtin(self):
        """Restaura tendencias built-in (conserva las custom)."""
        db = self._fresh()
        self._db = db
        for k, v in CURRENT_TRENDS.items():
            self._db[k] = {**v, "id": k, "builtin": True}
        self._save()


# ── Style Learner: base de datos de estilos aprendidos ───────────────────

class StyleLearnerDB:
    """Almacena y recupera estilos aprendidos de imágenes de referencia."""

    def __init__(self, data_dir: Path):
        self._dir = data_dir / "learned_styles"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._dir / "index.json"
        self._index = self._load_index()

    def _load_index(self) -> dict:
        if self._index_path.exists():
            try:
                loaded = json.loads(self._index_path.read_text())
                # Debe ser un dict {id: estilo}. Si quedó como lista u otro tipo,
                # arrancamos vacío en vez de propagar un 500 al panel.
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
        return {}

    def _save_index(self):
        # read-modify-write: el backend corre con --workers 2 y cada worker tiene
        # su propio StyleLearnerDB en memoria. Si solo escribiéramos self._index,
        # el último worker en escribir sobreescribiría los estilos que persistió
        # el otro (race). Se re-lee el disco y se mergea antes de escribir.
        merged = self._index
        try:
            if self._index_path.exists():
                disk = json.loads(self._index_path.read_text())
                if isinstance(disk, dict):
                    merged = {**disk, **self._index}
        except Exception:
            merged = self._index
        self._index_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2))

    def save_style(self, name: str, description: str, prompt_modifier: str,
                   negative_modifier: str, reference_count: int,
                   garment_type: str = "tshirt",
                   sides: list | None = None,
                   key_colors: list | None = None,
                   commercial_appeal: str = "",
                   style_id: str | None = None,
                   minio_objects: dict | None = None,
                   # v47: campos de composición espacial
                   composition_layout: str = "",
                   text_treatment: str = "",
                   visual_hierarchy: str = "",
                   spatial_proportions: str = "") -> str:
        """Guarda un estilo aprendido. Retorna el ID del estilo.

        Si se pasa style_id, usa ese en lugar de generar uno nuevo.
        minio_objects: dict de {side_key: object_name} con las imágenes en MinIO.
        v47: composition_layout, text_treatment, visual_hierarchy, spatial_proportions
             capturan CÓMO se organiza el espacio, no solo QUÉ técnica se usa.
        """
        if style_id is None:
            style_id = uuid.uuid4().hex[:8]
        # parte del disco, no de la copia cacheada del worker: si no, un
        # borrado hecho por el otro worker vuelve con cada guardado
        current = self._fresh()
        current[style_id] = {
            "id": style_id,
            "name": name,
            "description": description,
            "prompt_modifier": prompt_modifier,
            "negative_modifier": negative_modifier,
            "reference_count": reference_count,
            "garment_type": garment_type,
            "sides": sides or [],
            "key_colors": key_colors or [],
            "commercial_appeal": commercial_appeal,
            "minio_objects": minio_objects or {},
            # v47: composición espacial
            "composition_layout":    composition_layout,
            "text_treatment":        text_treatment,
            "visual_hierarchy":      visual_hierarchy,
            "spatial_proportions":   spatial_proportions,
            "created_at": datetime.datetime.now().isoformat(),
        }
        self._index = current
        self._index_path.write_text(
            json.dumps(current, ensure_ascii=False, indent=2)
        )
        return style_id

    def _fresh(self) -> dict:
        """Relee el índice del disco.

        El backend corre con --workers 2 y skills.py crea un StyleLearnerDB a
        nivel de módulo, así que cada worker tiene su propia copia en memoria.
        Un estilo aprendido por el worker A nunca llegaba al worker B: la misma
        llamada a GET /learned-styles alternaba entre 1 y 0 estilos según el
        worker que atendiera. Todos los lectores pasan por acá.
        """
        return self._load_index()

    def list_styles(self) -> list[dict]:
        return list(self._fresh().values())

    def get_style(self, style_id: str) -> dict | None:
        return self._fresh().get(style_id)

    def delete_style(self, style_id: str) -> bool:
        current = self._fresh()
        if style_id in current:
            del current[style_id]
            self._index_path.write_text(
                json.dumps(current, ensure_ascii=False, indent=2)
            )
            self._index = current
            return True
        return False

    # v73.6 — edición de un estilo aprendido (PUT learn-style). Clona el patrón
    # delete: muta _index[style_id] con merge PARCIAL (solo los campos que vengan,
    # None = no se toca) + _save_index() + devuelve el dict actualizado. 404 si no existe.
    def update_style(self, style_id: str, **fields) -> dict | None:
        current = self._fresh()
        if style_id not in current:
            return None
        target = current[style_id]
        updatable = ("name", "description", "prompt_modifier", "negative_modifier",
                     "garment_type", "key_colors", "prompt_suffix", "negative_suffix")
        for k, v in fields.items():
            if k in updatable and v is not None:
                target[k] = v
        self._index = current
        self._save_index()
        return dict(target)


# ── Commercial Pack Builder ───────────────────────────────────────────────

class CommercialPackSpec:
    """Genera especificaciones de producción para un diseño."""

    @staticmethod
    def generate_spec(design_name: str, colors: list[str], style: str, garments: list[str]) -> dict:
        return {
            "design_name": design_name,
            "production_specs": {
                "resolution": "3000x3000px @ 300dpi",
                "format": "PNG con fondo blanco",
                "color_mode": "RGB (convertir a CMYK para offset)",
                "max_print_colors": 6,
                "print_methods": ["DTG (recomendado)", "Serigrafía", "Sublimación"],
            },
            "color_palette": colors,
            "garment_placements": {
                g: _garment_placement(g) for g in garments
            },
            "pricing_estimate": {
                "dtg_unit_cost": "$8-15 USD",
                "screen_print_setup": "$150-200 USD + $3-8/unidad (min 50pcs)",
                "suggested_retail": "$30-55 USD",
                "margin_dtg": "50-70%",
            },
            "ready_for_production": True,
            "platforms": ["Printful", "Printify", "TeeSpring", "Merch by Amazon"],
        }


def _garment_placement(garment: str) -> dict:
    placements = {
        "tshirt": {"area": "Centro pecho", "size": "28x28cm", "position": "8cm desde cuello"},
        "hoodie": {"area": "Centro pecho", "size": "28x28cm", "position": "10cm desde cuello"},
        "totebag": {"area": "Centro frontal", "size": "25x25cm", "position": "Centrado"},
        "cap": {"area": "Panel frontal", "size": "7x5cm", "position": "Centro"},
        "longsleeve": {"area": "Centro pecho", "size": "25x25cm", "position": "8cm desde cuello"},
        "poster": {"area": "Full bleed", "size": "A2/A3", "position": "Con márgenes 1cm"},
    }
    return placements.get(garment, {"area": "Centro", "size": "25x25cm", "position": "Centrado"})


# ── Trend-aware Prompt Builder ────────────────────────────────────────────

def build_trend_section(trend_key: str | None) -> str:
    """La sección de tendencia YA redactada, para mandarla por RPC al orquestrador.

    El worker resuelve la tendencia acá y manda el texto, no la clave: el
    contenedor del orquestrador monta ./orchestrator como /app y no tiene
    `infrastructure.skills`, así que si le pasáramos la clave no podría
    resolver CURRENT_TRENDS y la sección saldría vacía sin ningún error.
    La redacción queda así en un solo lado.
    """
    if not trend_key:
        return ""
    tr = CURRENT_TRENDS.get(trend_key) or {}
    suf, neg = tr.get("prompt_suffix", ""), tr.get("negative_suffix", "")
    if not suf:
        return ""
    return (
        f"\n\nTENDENCIA ELEGIDA (obligatorio — define el LOOK):"
        f"\n- {suf}"
        + (f"\n- Evitar: {neg}" if neg else "")
        + "\nEl resultado tiene que leerse como esa tendencia, no como "
          " merch genérico. Aplícala sobre el sujeto de la idea, sin "
          "cambiar el sujeto."
    )


def build_trend_prompt(base_prompt: str, trend_key: str, style: str, garment: str,
                        learned_style: dict | None = None) -> tuple[str, str]:
    """
    Construye un prompt enriquecido con tendencias de moda y estilo aprendido.
    """
    trend = CURRENT_TRENDS.get(trend_key, {})
    trend_suffix = trend.get("prompt_suffix", "")
    trend_negative = trend.get("negative_suffix", "")

    learned_modifier = ""
    learned_negative = ""
    if learned_style:
        learned_modifier = learned_style.get("prompt_modifier", "")
        learned_negative = learned_style.get("negative_modifier", "")

    parts = [p for p in [base_prompt, trend_suffix, learned_modifier] if p]
    # FIX v58: eliminado sufijo genérico "trending streetwear design" que homogenizaba
    # todos los artworks hacia el mismo estilo visual. El prompt base ya define
    # la identidad; solo añadimos specs técnicas de producción neutrales.
    prompt = (
        ", ".join(parts) +
        ", isolated graphic composition, pure white background, high contrast, "
        "DTG print ready, no background elements, no text, no letters"
    )

    neg_parts = [p for p in [trend_negative, learned_negative] if p]
    # FIX v58: negative extendido para bloquear clichés visuales recurrentes
    # (hombre de traje, rayos de sol tipo propaganda, siluetas genéricas).
    # v58.1: añadido bloqueo de "figura encapuchada + luna llena" — el segundo
    # arquetipo de mode-collapse más común en temas oscuros/misteriosos.
    negative = (
        "blurry, low quality, watermark, distorted, complex background, "
        "busy background, gradient background, photorealistic, photograph, "
        "man in suit, silhouette with sunrays, propaganda poster style, "
        "obey poster style, generic motivational graphic, stock vector, "
        "floating logo, plain symbol on dark background, clipart, "
        "man pointing finger, radial sunburst, corporate graphic, "
        "hooded figure facing moon, cloaked silhouette back view, robed mysterious figure, "
        "person standing before full moon, lone figure against circular glow, cape silhouette, "
        "generic hooded character, dark fantasy stock silhouette, figure with hood from behind, "
        "artist signature, cursive signature in corner, monogram, autograph, hand-signed name, "
        "scribbled artist name, fake authenticity mark, painter signature bottom right, "
        + (", ".join(neg_parts) if neg_parts else "")
    )

    return prompt, negative


# ── Analyze reference images with vision ─────────────────────────────────

# v73.4 — robustez de la visión: reintento único con backoff corto para fallos
# transitorios de red/VRAM (mismo patrón que _ANALYZE_RETRYABLE del worker).
_VISION_RETRYABLE = (
    httpx.ReadTimeout,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.TimeoutException,
    asyncio.TimeoutError,
)
_VISION_RETRY_BACKOFF_S = 5.0

class _VisionHttpError(RuntimeError):
    """v73.4 — fallo HTTP de la visión llava (5xx = transitorio/reintentable)."""
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"llava HTTP {status}")

# v73.4 — confirmar VRAM libre antes de cargar llava (el /free era fire-and-forget).
_VRAM_FREE_MIN_FRACTION   = 0.85
_VRAM_FREE_POLL_ATTEMPTS  = 3
_VRAM_FREE_POLL_GAP_S     = 2.0


async def _free_vram_for_vision() -> float:
    """v73.4 — libera VRAM de ComfyUI (Flux) y CONFIRMA que quedó libre antes
    de que llava intente cargar en la misma GPU. Antes era `POST /free` +
    `except: pass` (fire-and-forget): si ComfyUI no terminaba de descargar,
    llava cargaba por encima → OOM/timeout → la imagen fallaba en silencio →
    el estilo caía al fallback genérico. Retorna la fracción de VRAM libre
    tras reintentos limitados sobre /system_stats (0.0 si no se pudo verificar).
    """
    comfyui_url = os.getenv("COMFYUI_URL", "http://comfyui:18188")
    try:
        async with httpx.AsyncClient(timeout=10.0) as _c:
            await _c.post(f"{comfyui_url}/free",
                          json={"unload_models": True, "free_memory": True})
    except Exception as _e:
        import logging
        logging.getLogger(__name__).warning(
            f"_free_vram_for_vision: /free no respondió ({type(_e).__name__}) — "
            "seguimos (el reintento de visión cubre el resto)"
        )
        return 0.0

    free_frac = 0.0
    for _attempt in range(_VRAM_FREE_POLL_ATTEMPTS):
        try:
            async with httpx.AsyncClient(timeout=5.0) as _c:
                _stats = (await _c.get(f"{comfyui_url}/system_stats")).json()
            _vf = _vt = None
            _dev = _stats.get("devices") or []
            if _dev:
                _vf = _dev[0].get("vram_free")
                _vt = _dev[0].get("vram_total")
            if not _vt:
                _sys = _stats.get("system", {})
                _vf = _sys.get("vram_free")
                _vt = _sys.get("vram_total")
            if _vt:
                free_frac = (_vf or 0) / max(1, _vt)
            if free_frac >= _VRAM_FREE_MIN_FRACTION:
                return free_frac
        except Exception as _e:
            import logging
            logging.getLogger(__name__).warning(
                f"_free_vram_for_vision: /system_stats falló ({type(_e).__name__}) — "
                f"intento {_attempt + 1}/{_VRAM_FREE_POLL_ATTEMPTS}"
            )
        await asyncio.sleep(_VRAM_FREE_POLL_GAP_S)

    import logging
    logging.getLogger(__name__).warning(
        f"_free_vram_for_vision: {free_frac:.0%} VRAM libre tras /free "
        f"(< {_VRAM_FREE_MIN_FRACTION:.0%}) — prosiguiendo con riesgo"
    )
    return free_frac


async def analyze_reference_images(
    image_paths: list,          # list[Path] o list[tuple[Path, str]] con etiqueta
    ollama_url: str,
    model: str = None,
    garment_type: str = "tshirt",
    has_front: bool = False,
    has_back: bool = False,
) -> dict:
    """
    Usa Ollama con modelo de visión para analizar imágenes de referencia
    (frente, reverso o libres) y extraer el estilo completo del diseño.
    """
    # Resolución del modelo de visión desde env (default llava:7b, más liviano)
    if model is None:
        model = os.getenv("OLLAMA_VISION_MODEL", "llava:7b")

    text_model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    # v73.4 — liberar y CONFIRMAR VRAM antes de visionar (no fire-and-forget).
    await _free_vram_for_vision()

    # v73.4 — telemetría: cuántas imágenes entraron al análisis con descripción
    # útil (attached) vs cuántas fallaron y caen al fallback (failed).
    attached = 0
    failed = 0
    descriptions = []  # v73.4 FIX — huérfana de mi refactor: la lista se USABA (552/556) y mi subagente backend le comió el init. Reintroducida en su scope real (junto a attached/failed).

    for item in image_paths[:5]:
        # Soportar tanto Path plano como (Path, label)
        if isinstance(item, tuple):
            img_path, label = item
        else:
            img_path, label = item, "referencia"

        side_context = ""
        if label == "frente":
            side_context = "This is the FRONT side of the garment. "
        elif label == "reverso":
            side_context = "This is the BACK side of the garment. "

        full_context = ""
        if has_front and has_back:
            full_context = (
                f"This design has both FRONT and BACK sides. "
                f"You are analyzing the {label} side of a {garment_type}. "
            )
        elif has_front:
            full_context = f"This is a {garment_type} design (front side only). "
        elif has_back:
            full_context = f"This is a {garment_type} design (back side only). "

        try:
            img_data = base64.b64encode(img_path.read_bytes()).decode()
            response_text = ""
            for _attempt in range(2):  # v73.4: 1 reintento con backoff corto
                _exc = None
                try:
                    async with httpx.AsyncClient(timeout=120.0) as c:
                        resp = await c.post(
                            f"{ollama_url}/api/generate",
                            json={
                                "model": model,
                                "prompt": (
                                    f"{full_context}{side_context}"
                                    f"Analyze the GRAPHIC DESIGN / ARTWORK printed on this {garment_type}. "
                                    "Focus ONLY on the printed graphic/illustration/design — NOT the garment itself. "
                                    "Answer each point separately:\n"
                                    "1) ART STYLE: illustration technique (lineart, vintage engraving, bold illustration, minimal vector, screen print, etc.)\n"
                                    "2) COLOR PALETTE: list specific hex codes or color names of the artwork\n"
                                    "3) VISUAL ELEMENTS: what objects, figures, symbols, or motifs appear\n"
                                    "4) COMPOSITION LAYOUT: describe how the space is divided. What percentage of the area does the main element occupy? Is there a large text element? Where is it positioned (top, center, bottom, left, right)? Is there a secondary graphic element and where?\n"
                                    "5) VISUAL HIERARCHY: what do you see FIRST (dominant element), SECOND (supporting element), THIRD (detail you notice on closer look)?\n"
                                    "6) TEXT TREATMENT: is there any typography? If yes: what style (bold, condensed, script, distressed), how large relative to the graphic, and where is it placed?\n"
                                    "7) SPATIAL PROPORTIONS: estimate the rough split — e.g. '70% graphic, 30% empty space' or 'text takes top 40%, illustration takes bottom 60%'\n"
                                    "8) FLUX PROMPT KEYWORDS: technical words that would recreate JUST THIS GRAPHIC ARTWORK on white background, DTG print-ready.\n"
                                    "Be specific and technical. Think as a print designer who needs to brief another designer."
                                ),
                                "images": [img_data],
                                "stream": False,
                            }
                        )
                        if resp.status_code == 200:
                            response_text = resp.json().get("response", "")
                            break
                        # v73.4: 5xx = fallo transitorio (llava recargando/VRAM) →
                        # reintentable; 4xx = petición mala, no reintentar.
                        _exc = _VisionHttpError(resp.status_code)
                        if resp.status_code < 500:
                            break
                except _VISION_RETRYABLE as _ve:
                    _exc = _ve
                if _attempt == 0:
                    import logging
                    logging.getLogger(__name__).warning(
                        f"analyze_reference_images: reintento de visión '{label}' "
                        f"({_exc.__class__.__name__ if _exc else 'desconocido'})"
                    )
                    await asyncio.sleep(_VISION_RETRY_BACKOFF_S)
                    continue
                raise _exc if _exc else RuntimeError("llava falló tras reintento")
            if not response_text:
                raise RuntimeError("llava no devolvió descripción")
            descriptions.append((label, response_text))
            attached += 1
        except Exception as e:
            import logging
            # BUG-STYLE-1 FIX: antes acumulaba un string de error sin loggear nada
            logging.getLogger(__name__).warning(
                f"analyze_reference_images: error analizando imagen '{label}': {type(e).__name__}: {e}"
            )
            descriptions.append((label, f"Error analizando imagen: {e}"))
            failed += 1

    if not descriptions:
        return {
            "error": "No se pudieron analizar las imágenes",
            # v73.4 — telemetría también en el error
            "photos_attached": attached,
            "photos_failed":   failed,
            "vision_model":    model,
        }

    # Sintetizar las descripciones en un estilo unificado
    # descriptions es lista de (label, text)
    has_both_sides = has_front and has_back
    combined_parts = []
    for label, text in descriptions:
        side_header = f"Lado {label.upper()} del {garment_type}" if label in ("frente", "reverso") else f"Imagen ({label})"
        combined_parts.append(f"{side_header}:\n{text}")
    combined = "\n\n".join(combined_parts)

    garment_context = ""
    if has_both_sides:
        garment_context = (
            f"\n\nIMPORTANTE: Tienes análisis del FRENTE y el REVERSO del mismo {garment_type}. "
            "El estilo aprendido debe cubrir el diseño COMPLETO (ambos lados). "
            "En el prompt_modifier indica qué elementos van al frente y cuáles al reverso."
        )
    elif has_back and not has_front:
        # BUG-BACK FIX: cuando solo se sube el reverso, indicar al modelo de síntesis
        # que el prompt_modifier debe especificar que el arte va en la espalda de la prenda.
        garment_context = (
            f"\n\nIMPORTANTE: Solo tienes el REVERSO del {garment_type}. "
            "El estilo aprendido corresponde al diseño de la espalda. "
            "En el prompt_modifier indica explícitamente que el arte es para el back/reverse side."
        )
    elif has_front and not has_back:
        garment_context = (
            f"\n\nNota: solo tienes el FRENTE del {garment_type}. "
            "El prompt_modifier debe describir el arte del lado frontal."
        )

    try:
        async with httpx.AsyncClient(timeout=60.0) as c:
            resp = await c.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": text_model,  # modelo de texto para síntesis (desde env OLLAMA_MODEL)
                    "messages": [
                        {"role": "system", "content": "Eres un experto en diseño gráfico para ropa y prompts para Stable Diffusion/Flux. Tu especialidad es describir ARTE GRÁFICO DE ESTAMPADO — ilustraciones, símbolos y gráficos aislados que van impresos en camisetas, no escenas ni ambientes."},
                        {"role": "user", "content": (
                            f"Analiza estas descripciones del arte gráfico impreso en ropa:{garment_context}\n\n{combined}\n\n"
                            "Sintetiza el estilo del ARTE GRÁFICO DE ESTAMPADO y responde SOLO con JSON (sin markdown):\n"
                            '{"name": "nombre descriptivo del estilo gráfico", '
                            '"description": "descripción en español del arte gráfico (qué tipo de ilustración, técnica, acabado)", '
                            '"prompt_modifier": "palabras clave en inglés para Flux: estilo de ilustración, técnica de línea, nivel de detalle — para generar artwork aislado", '
                            '"negative_modifier": "elementos a evitar: background scene, environment, photograph, person wearing, realistic setting", '
                            '"key_colors": ["#hex1", "#hex2", "#hex3"], '
                            '"commercial_appeal": "mercado objetivo y tipo de producto", '
                            '"composition_layout": "describe how space is divided in this design — e.g. large typography top 50% + centered illustration bottom 40% + small logo bottom 10%, or full-bleed centered graphic with negative space framing", '
                            '"text_treatment": "typography details if present: style (bold condensed / distressed / script), size relative to graphic, position — or NONE if no text", '
                            '"visual_hierarchy": "first dominant element the eye hits, then secondary element, then detail discovered on close inspection", '
                            '"spatial_proportions": "approximate space distribution — e.g. main graphic 65% / text 25% / empty space 10%, or centered 80% graphic with 20% breathing room"}'
                        )},
                    ],
                    "stream": False,
                    # BUG-STYLE-1 FIX: num_ctx explícito para que el combined de descripciones
                    # de visión (puede ser largo) no quede truncado durante la síntesis.
                    "options": {"temperature": 0.3, "num_ctx": 4096},
                }
            )
            if resp.status_code == 200:
                raw = resp.json()["message"]["content"]
                import re
                m = re.search(r'\{[\s\S]*\}', raw)
                if m:
                    # v73.4: telemetría de visión en la respuesta aprendida
                    _parsed = json.loads(m.group())
                    _parsed["photos_attached"] = attached
                    _parsed["photos_failed"]   = failed
                    _parsed["vision_model"]    = model
                    return _parsed
                # BUG-STYLE-1 FIX: si el modelo respondió pero sin JSON parseable, loggear
                import logging
                logging.getLogger(__name__).warning(
                    f"analyze_reference_images: síntesis OK pero sin JSON válido — "
                    f"respuesta (300 chars): {raw[:300]}"
                )
            else:
                import logging
                logging.getLogger(__name__).warning(
                    f"analyze_reference_images: síntesis HTTP {resp.status_code} — {resp.text[:200]}"
                )
    except Exception as e:
        import logging
        # BUG-STYLE-1 FIX: antes era 'pass' silencioso — ahora loggeamos para diagnóstico
        logging.getLogger(__name__).error(
            f"analyze_reference_images: excepción en síntesis con {text_model}: {type(e).__name__}: {e}"
        )

    return {
        "name": "Estilo personalizado",
        "description": "Estilo aprendido de imágenes de referencia",
        "prompt_modifier": "custom style, reference-based design",
        "negative_modifier": "",
        "key_colors": [],
        "commercial_appeal": "General",
        # v73.4: telemetría de visión también en el fallback
        "photos_attached": attached,
        "photos_failed":   failed,
        "vision_model":    model,
    }


# ── Auto-match: recomienda el mejor estilo para una idea ──────────────────

async def match_style_to_idea(
    idea: dict,
    styles: list[dict],
    ollama_url: str,
) -> dict | None:
    """
    Usa Ollama para comparar una idea de diseño contra los estilos aprendidos
    y devuelve el que mejor encaja con un score de compatibilidad.

    Retorna:
        {
          "style_id": str,
          "style_name": str,
          "score": int,          # 0-100
          "reason": str,         # explicación breve en español
          "ranked": [            # todos los estilos rankeados
            {"style_id": str, "style_name": str, "score": int, "reason": str}
          ]
        }
    o None si no hay estilos o el matching falla.
    """
    if not styles:
        return None

    text_model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    idea_summary = (
        f"Nombre: {idea.get('nombre', '')}\n"
        f"Tipo: {idea.get('tipo', '')}\n"
        f"Descripción: {idea.get('descripcion', '')}\n"
        f"Elemento central: {idea.get('elemento_central', '')}\n"
        f"Prompt base: {idea.get('prompt_en', '')}"
    )

    styles_summary = "\n".join([
        f"[{i+1}] ID={s['id']} Nombre='{s.get('name','')}' "
        f"Descripción='{s.get('description','')}' "
        f"Técnica='{s.get('prompt_modifier','')}'"
        for i, s in enumerate(styles)
    ])

    prompt = (
        f"Eres un director creativo experto en diseño gráfico para ropa.\n\n"
        f"IDEA DE DISEÑO:\n{idea_summary}\n\n"
        f"ESTILOS GRÁFICOS DISPONIBLES:\n{styles_summary}\n\n"
        f"Analiza qué estilo gráfico encaja mejor con esta idea de diseño. "
        f"Considera: compatibilidad de técnica gráfica, mood, tipo de arte, paleta potencial.\n\n"
        f"Responde SOLO con JSON:\n"
        f'{{"ranked": ['
        f'{{"style_id": "id", "style_name": "nombre", "score": 85, "reason": "explicación breve"}}'
        f'], "best_id": "id_del_mejor"}}'
    )

    try:
        async with httpx.AsyncClient(timeout=60.0) as c:
            resp = await c.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": text_model,
                    "messages": [
                        {"role": "system", "content": "Eres un experto en diseño gráfico. Responde SOLO con JSON válido, sin markdown."},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "options": {"temperature": 0.2, "num_ctx": 2048},
                },
            )
            if resp.status_code != 200:
                return None

            raw = resp.json()["message"]["content"]
            import re
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                return None

            data    = json.loads(m.group())
            ranked  = data.get("ranked", [])
            best_id = data.get("best_id", "")

            # Enriquecer con datos completos del estilo
            style_map = {s["id"]: s for s in styles}
            ranked_full = []
            for r in ranked:
                sid  = r.get("style_id", "")
                s    = style_map.get(sid, {})
                ranked_full.append({
                    "style_id":    sid,
                    "style_name":  r.get("style_name", s.get("name", "")),
                    "score":       int(r.get("score", 0)),
                    "reason":      r.get("reason", ""),
                    "garment_type": s.get("garment_type", ""),
                    "description": s.get("description", ""),
                })
            ranked_full.sort(key=lambda x: x["score"], reverse=True)

            best = ranked_full[0] if ranked_full else None
            if not best:
                return None

            return {
                "style_id":   best["style_id"],
                "style_name": best["style_name"],
                "score":      best["score"],
                "reason":     best["reason"],
                "ranked":     ranked_full,
            }

    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"match_style_to_idea error: {e}")
        return None
