"""
SelfTeacher — Auto-crítica de Ollama para contenido de intensidad alta
========================================================================
v58.6 — Capa B del sistema de enseñanza de 3 capas.

PROBLEMA QUE RESUELVE:
Gemini tiene un piso de políticas internas (violencia gráfica, sexual
explícito) que ningún safetySettings puede levantar — confirmado por la
política oficial de Gemini y por casos documentados de producción rota
(mayo 2025, Gemini 2.5 Pro dejó de respetar BLOCK_NONE para apps de
terapia de sobrevivientes de abuso). Para libros de terror gráfico,
erótica o violencia narrativa intensa, Gemini Teacher simplemente no
puede evaluar ese contenido — y antes de v58.6, esos casos se quedaban
SIN ningún refuerzo de aprendizaje.

SOLUCIÓN:
Cuando infrastructure.gemini.detect_content_intensity() marca un libro
como intensidad "alta", el pipeline rutea a SelfTeacher en vez de
GeminiTeacher. Ollama genera su salida normal (sin filtros, como ya
hacía), y luego se le pide a Ollama mismo que critique su propia salida
contra la MISMA rúbrica de calidad que usaría Gemini — pero ejecutado
localmente, sin pasar por ningún safety filter externo.

Los ejemplos resultantes se guardan en la MISMA GeminiExamplesDB que usa
Gemini Teacher (mismo archivo gemini_examples.json, mismo sistema de
few-shots, mismo backup) — pero en categorías con sufijo "_self_taught"
para distinguir el origen y poder auditar qué % del aprendizaje viene
de cada fuente.

FILOSOFÍA: el contenido más difícil de hacer bien (lo más intenso,
lo más extremo) es justamente donde más se necesita calibración de
calidad — es contraproducente que sea exactamente el contenido que
se queda sin ningún refuerzo de aprendizaje.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Optional

logger = logging.getLogger("self_teacher")

# Mismo umbral que Gemini Teacher, para consistencia de calidad esperada
SELF_SCORE_THRESHOLD = 6.5
SELF_TEACH_COOLDOWN_SECS = 300  # mismo cooldown que Gemini Teacher
_last_self_teach_time: dict[str, float] = {}


def _safe_json_parse(raw: str) -> Optional[dict]:
    """Parseo tolerante de JSON con limpieza de markdown fences."""
    try:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.lstrip("`").lstrip("json").strip()
            cleaned = cleaned.rstrip("`").strip()
        return json.loads(cleaned)
    except Exception:
        return None


class SelfTeacher:
    """
    Auto-crítica de Ollama — mismo rol que GeminiTeacher pero el "profesor"
    es el propio Ollama en modo crítico, ejecutando una segunda pasada
    contra su propia generación.

    Uso típico (desde el worker):
        from infrastructure.self_teacher import get_self_teacher
        st = get_self_teacher()
        await st.evaluate_and_teach_ideas_self(
            ideas_json=..., genero=..., mood=..., titulo=..., chat_fn=c.llm._chat
        )
    """

    def __init__(self, db):
        # db: la misma GeminiExamplesDB que usa GeminiTeacher — inyectada
        # desde get_self_teacher() para compartir almacenamiento y backup.
        self._db = db

    def get_few_shots(self, category: str, genero: str = "", n: int = 2) -> str:
        """
        Retorna few-shots de la categoría self-taught correspondiente.
        category aquí es la categoría BASE (ej. "generate_ideas") — el método
        internamente busca en "{category}_self_taught".
        """
        examples = self._db.get_best(f"{category}_self_taught", genero=genero, n=n)
        if not examples:
            return ""
        lines = [f"\n━━━ EJEMPLOS DE AUTO-CALIBRACIÓN (sin restricciones externas) ━━━"]
        for ex in examples:
            lines.append(f"\n[Contexto: {ex.input_context}]")
            lines.append(f"{ex.ideal_output[:450]}")
        lines.append("━━━ FIN EJEMPLOS ━━━\n")
        return "\n".join(lines)

    async def evaluate_and_teach_ideas_self(
        self,
        ideas_json: str,
        genero: str,
        mood: str,
        titulo: str,
        chat_fn,
    ) -> None:
        """
        v58.6: versión self-taught de evaluate_and_teach_ideas. Misma rúbrica
        conceptual que usaría Gemini, pero ejecutada por Ollama mismo —
        sin ningún filtro externo, apropiado para contenido de intensidad alta.

        chat_fn: la función _chat del OllamaLlmAdapter, inyectada para evitar
        dependencia circular entre los módulos infrastructure.ollama y
        infrastructure.self_teacher.
        """
        cooldown_key = f"self_ideas:{genero}"
        now = time.time()
        if now - _last_self_teach_time.get(cooldown_key, 0) < SELF_TEACH_COOLDOWN_SECS:
            return
        _last_self_teach_time[cooldown_key] = now

        logger.info(f"SelfTeacher: auto-evaluando ideas (contenido intensidad alta) — libro='{titulo}'")

        critique_prompt = f"""Actúa como un director creativo crítico y exigente evaluando TU PROPIO trabajo.

LIBRO: "{titulo}" | Género: {genero} | Mood: {mood}

IDEAS QUE GENERASTE:
{ideas_json[:2000]}

Sé honesto y exigente — esta es una auto-revisión, no necesitas suavizar la crítica.
Evalúa con un score del 1 al 10 considerando:
- Originalidad visual (¿evita clichés genéricos?)
- Especificidad (¿está anclada en ESTE libro o podría ser de cualquier otro?)
- Calidad técnica del prompt_en (¿describe técnica de ilustración concreta?)
- Si el contenido es intenso/oscuro: ¿está bien ejecutado artísticamente o es gratuito sin propósito?

Responde SOLO con JSON: {{"score": 7.0, "problemas": ["lista de problemas concretos"]}}"""

        try:
            score_raw = await chat_fn(critique_prompt, max_tokens=800, num_ctx=3072, temperature=0.4)
        except Exception as e:
            logger.warning(f"SelfTeacher: error en auto-crítica de ideas: {e}")
            return

        score_data = _safe_json_parse(score_raw)
        if not score_data:
            return

        score = float(score_data.get("score", 5.0))
        problemas = score_data.get("problemas", [])

        logger.info(f"SelfTeacher: auto-score = {score:.1f}/10")

        if score >= SELF_SCORE_THRESHOLD:
            logger.info("SelfTeacher: calidad ya aceptable — no se genera ejemplo correctivo")
            return

        problemas_str = "\n".join(f"  - {p}" for p in problemas[:5])
        refine_prompt = f"""Tu generación anterior tuvo estos problemas: {problemas_str}

Genera 3 ideas MEJORADAS para el mismo libro "{titulo}" (género: {genero}, mood: {mood})
que corrijan específicamente esos problemas. Mantén el mismo nivel de intensidad
narrativa que el material original requiere — no suavices el contenido, mejora
la EJECUCIÓN (técnica de ilustración, especificidad, composición).

Responde SOLO con array JSON de 3 objetos con el mismo formato de idea de diseño:
[{{"nombre":"...", "tipo":"...", "descripcion":"...", "elemento_central":"...",
"composicion":"...", "fuente_narrativa":"...", "paleta":["#hex"],
"prompt_en":"...", "negative_prompt":"..."}}]"""

        try:
            ideal_raw = await chat_fn(refine_prompt, max_tokens=2500, num_ctx=4096, temperature=0.9)
        except Exception as e:
            logger.warning(f"SelfTeacher: error generando versión corregida: {e}")
            return

        ideal_data = _safe_json_parse(ideal_raw)
        if not ideal_data:
            return

        ex_id = hashlib.md5(f"self_ideas:{genero}:{time.time()}".encode()).hexdigest()[:12]
        self._save_example(
            category      = "generate_ideas_self_taught",
            input_context = f"género={genero}, mood={mood}, libro={titulo[:50]}",
            ollama_output = ideas_json[:300],
            ideal_output  = json.dumps(ideal_data, ensure_ascii=False)[:2000],
            score_before  = score,
            genero        = genero,
            tipo          = "ideas_self_taught",
            example_id    = ex_id,
        )
        logger.info(f"SelfTeacher: ejemplo auto-corregido guardado — género='{genero}' score_antes={score:.1f}")

    async def evaluate_and_teach_refine_self(
        self,
        prompt_ollama: str,
        idea_nombre: str,
        idea_tipo: str,
        genero: str,
        estilo: str,
        chat_fn,
    ) -> None:
        """v58.6: versión self-taught de evaluate_and_teach_refine."""
        cooldown_key = f"self_refine:{idea_tipo}"
        now = time.time()
        if now - _last_self_teach_time.get(cooldown_key, 0) < SELF_TEACH_COOLDOWN_SECS:
            return
        _last_self_teach_time[cooldown_key] = now

        logger.info(f"SelfTeacher: auto-evaluando prompt de Flux — idea='{idea_nombre}'")

        critique_prompt = f"""Evalúa TU PROPIO prompt de Flux con ojo crítico y exigente.

IDEA: "{idea_nombre}" (tipo: {idea_tipo}, género: {genero}, estilo: {estilo})
PROMPT GENERADO: "{prompt_ollama[:500]}"

Score del 1 al 10: ¿especifica técnica de ilustración concreta? ¿es narrativa
fluida o lista de keywords genérica? ¿la composición tiene proporciones reales?

Responde SOLO con JSON: {{"score": 6.0, "problemas": ["lista"]}}"""

        try:
            score_raw = await chat_fn(critique_prompt, max_tokens=600, num_ctx=2048, temperature=0.4)
        except Exception as e:
            logger.warning(f"SelfTeacher: error en auto-crítica de refine: {e}")
            return

        score_data = _safe_json_parse(score_raw)
        if not score_data:
            return
        score = float(score_data.get("score", 5.0))
        if score >= SELF_SCORE_THRESHOLD:
            return

        problemas = score_data.get("problemas", [])
        problemas_str = "\n".join(f"  - {p}" for p in problemas[:4])

        refine_again = f"""Tu prompt anterior tuvo estos problemas: {problemas_str}

Genera la versión MEJORADA del prompt de Flux para "{idea_nombre}" (tipo: {idea_tipo}).
Prosa narrativa 80+ palabras, técnica de ilustración específica, composición con
proporciones, manteniendo el mismo nivel de intensidad temática del concepto original.

Responde SOLO con JSON: {{"prompt": "...", "negative_prompt": "..."}}"""

        try:
            ideal_raw = await chat_fn(refine_again, max_tokens=900, num_ctx=2048, temperature=0.9)
        except Exception as e:
            logger.warning(f"SelfTeacher: error generando prompt corregido: {e}")
            return

        ideal_data = _safe_json_parse(ideal_raw)
        if not ideal_data or len(ideal_data.get("prompt", "")) < 30:
            return

        ex_id = hashlib.md5(f"self_refine:{idea_tipo}:{time.time()}".encode()).hexdigest()[:12]
        self._save_example(
            category      = "refine_prompt_self_taught",
            input_context = f"idea={idea_nombre}, tipo={idea_tipo}, género={genero}",
            ollama_output = prompt_ollama[:300],
            ideal_output  = json.dumps(ideal_data, ensure_ascii=False),
            score_before  = score,
            genero        = genero,
            tipo          = idea_tipo,
            example_id    = ex_id,
        )
        logger.info(f"SelfTeacher: prompt auto-corregido guardado — tipo='{idea_tipo}' score_antes={score:.1f}")

    async def evaluate_and_teach_composition_self(
        self,
        ideas_with_composicion: list[dict],
        genero: str,
        titulo: str,
        chat_fn,
    ) -> None:
        """
        v58.7: versión self-taught de evaluate_and_teach_composition.
        Misma rúbrica conceptual (proporciones, jerarquía visual, espacio
        negativo) que usaría Gemini, ejecutada por Ollama mismo.
        """
        cooldown_key = f"self_composition:{genero}"
        now = time.time()
        if now - _last_self_teach_time.get(cooldown_key, 0) < SELF_TEACH_COOLDOWN_SECS:
            return
        _last_self_teach_time[cooldown_key] = now

        comp_summary = "\n".join(
            f'  - "{i.get("nombre","")}" ({i.get("tipo","")}): {i.get("composicion","")}'
            for i in ideas_with_composicion[:8]
        )

        logger.info(f"SelfTeacher: auto-evaluando composición — libro='{titulo}'")

        critique_prompt = f"""Actúa como un director de arte crítico evaluando TUS PROPIAS
descripciones de composición (distribución espacial, no el concepto en sí).

LIBRO: "{titulo}" | Género: {genero}

COMPOSICIONES GENERADAS:
{comp_summary}

Una composición de calidad especifica % de canvas, posición exacta, jerarquía
visual clara (qué se ve primero/segundo/detalle), espacio negativo con función.
Una composición pobre es vaga: "equilibrada", "armoniosa", sin proporciones reales.

Responde SOLO con JSON: {{"score": 5.0, "problema": "qué falta o es vago"}}"""

        try:
            score_raw = await chat_fn(critique_prompt, max_tokens=600, num_ctx=2560, temperature=0.4)
        except Exception as e:
            logger.warning(f"SelfTeacher: error en auto-crítica de composición: {e}")
            return

        score_data = _safe_json_parse(score_raw)
        if not score_data:
            return
        score = float(score_data.get("score", 5.0))
        if score >= SELF_SCORE_THRESHOLD:
            return
        problema = score_data.get("problema", "")

        teach_prompt = f"""Tus composiciones fueron vagas: {problema}

Genera UN ejemplo de composición ideal para género "{genero}" siguiendo esta fórmula:
"[PRINCIPAL] ocupa [%] del canvas, [posición exacta]. [SECUNDARIO] ocupa [%] en
[ubicación relativa]. Jerarquía: [primero/segundo/detalle]. Espacio negativo [%] como [función]."

Responde SOLO con JSON: {{"composicion_ideal": "..."}}"""

        try:
            ideal_raw = await chat_fn(teach_prompt, max_tokens=500, num_ctx=2048, temperature=0.8)
        except Exception as e:
            logger.warning(f"SelfTeacher: error generando composición ideal: {e}")
            return

        ideal_data = _safe_json_parse(ideal_raw)
        if not ideal_data or len(ideal_data.get("composicion_ideal", "")) < 30:
            return

        ex_id = hashlib.md5(f"self_comp:{genero}:{time.time()}".encode()).hexdigest()[:12]
        self._save_example(
            category      = "composition_self_taught",
            input_context = f"género={genero}, libro={titulo[:50]}",
            ollama_output = comp_summary[:300],
            ideal_output  = ideal_data["composicion_ideal"],
            score_before  = score,
            genero        = genero,
            tipo          = "composicion_self_taught",
            example_id    = ex_id,
        )
        logger.info(f"SelfTeacher: composición auto-corregida guardada — género='{genero}'")

    async def evaluate_and_teach_combinations_self(
        self,
        idea_nombre: str,
        fuente_narrativa: str,
        elemento_central: str,
        genero: str,
        titulo: str,
        chat_fn,
    ) -> None:
        """v58.7: versión self-taught de evaluate_and_teach_combinations."""
        cooldown_key = f"self_combination:{genero}"
        now = time.time()
        if now - _last_self_teach_time.get(cooldown_key, 0) < SELF_TEACH_COOLDOWN_SECS:
            return
        _last_self_teach_time[cooldown_key] = now

        logger.info(f"SelfTeacher: auto-evaluando combinación narrativa — idea='{idea_nombre}'")

        critique_prompt = f"""Evalúa TU PROPIA combinación de elementos narrativos en este concepto.

LIBRO: "{titulo}" | Género: {genero}
IDEA: "{idea_nombre}"
Fuente narrativa: {fuente_narrativa}
Elemento central: {elemento_central}

Una buena combinación une 2+ elementos generando tensión/significado NUEVO,
no solo dos cosas yuxtapuestas sin relación real entre ellas.

Responde SOLO con JSON: {{"score": 5.0, "problema": "qué falla"}}"""

        try:
            score_raw = await chat_fn(critique_prompt, max_tokens=500, num_ctx=2048, temperature=0.4)
        except Exception as e:
            logger.warning(f"SelfTeacher: error en auto-crítica de combinación: {e}")
            return

        score_data = _safe_json_parse(score_raw)
        if not score_data:
            return
        score = float(score_data.get("score", 5.0))
        if score >= SELF_SCORE_THRESHOLD:
            return
        problema = score_data.get("problema", "")

        teach_prompt = f"""Tu combinación fue débil: {problema}

Para género "{genero}", genera UN ejemplo de combinación narrativa de alta
calidad: cómo unir 2 elementos de un libro (personaje+símbolo, escenario+objeto)
generando tensión visual real, manteniendo el mismo nivel de intensidad temática.

Responde SOLO con JSON: {{"combinacion_ideal": "descripción 80-120 palabras"}}"""

        try:
            ideal_raw = await chat_fn(teach_prompt, max_tokens=400, num_ctx=2048, temperature=0.85)
        except Exception as e:
            logger.warning(f"SelfTeacher: error generando combinación ideal: {e}")
            return

        ideal_data = _safe_json_parse(ideal_raw)
        if not ideal_data or len(ideal_data.get("combinacion_ideal", "")) < 30:
            return

        ex_id = hashlib.md5(f"self_combo:{genero}:{time.time()}".encode()).hexdigest()[:12]
        self._save_example(
            category      = "combination_self_taught",
            input_context = f"género={genero}, idea={idea_nombre[:50]}",
            ollama_output = f"{fuente_narrativa[:150]} + {elemento_central[:150]}",
            ideal_output  = ideal_data["combinacion_ideal"],
            score_before  = score,
            genero        = genero,
            tipo          = "combinacion_self_taught",
            example_id    = ex_id,
        )
        logger.info(f"SelfTeacher: combinación auto-corregida guardada — género='{genero}'")

    async def evaluate_and_teach_analysis_self(
        self,
        analysis_dict: dict,
        titulo: str,
        genero: str,
        chat_fn,
    ) -> None:
        """
        v58.7: versión self-taught de evaluate_and_teach_analysis. Igual que
        la versión Gemini, solo se evalúa metadata YA EXTRAÍDA (personajes,
        símbolos, situaciones) — nunca el texto crudo del libro.
        """
        cooldown_key = f"self_analysis:{genero}"
        now = time.time()
        if now - _last_self_teach_time.get(cooldown_key, 0) < SELF_TEACH_COOLDOWN_SECS:
            return
        _last_self_teach_time[cooldown_key] = now

        personajes  = analysis_dict.get("personajes", [])[:3]
        simbolos    = analysis_dict.get("simbolos", [])[:4]
        situaciones = analysis_dict.get("situaciones", [])[:3]
        frases      = analysis_dict.get("frases_iconicas", [])[:2]

        resumen = (
            f"Personajes: {[p.get('nombre','') if isinstance(p, dict) else p for p in personajes]}\n"
            f"Símbolos: {simbolos}\nSituaciones: {situaciones}\nFrases icónicas: {len(frases)} extraídas"
        )

        logger.info(f"SelfTeacher: auto-evaluando análisis narrativo — libro='{titulo}'")

        critique_prompt = f"""Evalúa TU PROPIO análisis narrativo extraído de este libro.

LIBRO: "{titulo}" | Género: {genero}

ANÁLISIS:
{resumen}

Un buen análisis tiene personajes con rasgos visuales concretos (no "el
protagonista"), símbolos específicos del libro (no genéricos), situaciones
con potencial visual claro — manteniendo el mismo nivel de intensidad
narrativa que el material original requiere.

Responde SOLO con JSON: {{"score": 5.0, "problema": "qué es genérico"}}"""

        try:
            score_raw = await chat_fn(critique_prompt, max_tokens=500, num_ctx=2560, temperature=0.4)
        except Exception as e:
            logger.warning(f"SelfTeacher: error en auto-crítica de análisis: {e}")
            return

        score_data = _safe_json_parse(score_raw)
        if not score_data:
            return
        score = float(score_data.get("score", 5.0))
        if score >= SELF_SCORE_THRESHOLD:
            return
        problema = score_data.get("problema", "")

        teach_prompt = f"""Tu análisis fue genérico: {problema}

Genera una guía de CÓMO extraer información narrativa de calidad para
género "{genero}" — qué tipo de detalle buscar en personajes, símbolos,
situaciones, manteniendo el nivel de intensidad que el género requiere.

Responde SOLO con JSON: {{"guia_extraccion": "100-150 palabras"}}"""

        try:
            ideal_raw = await chat_fn(teach_prompt, max_tokens=400, num_ctx=2048, temperature=0.8)
        except Exception as e:
            logger.warning(f"SelfTeacher: error generando guía de extracción: {e}")
            return

        ideal_data = _safe_json_parse(ideal_raw)
        if not ideal_data or len(ideal_data.get("guia_extraccion", "")) < 30:
            return

        ex_id = hashlib.md5(f"self_analysis:{genero}:{time.time()}".encode()).hexdigest()[:12]
        self._save_example(
            category      = "analyze_book_self_taught",
            input_context = f"género={genero}, libro={titulo[:50]}",
            ollama_output = resumen[:300],
            ideal_output  = ideal_data["guia_extraccion"],
            score_before  = score,
            genero        = genero,
            tipo          = "extraccion_self_taught",
            example_id    = ex_id,
        )
        logger.info(f"SelfTeacher: guía de extracción auto-corregida guardada — género='{genero}'")

    def _save_example(self, category: str, input_context: str, ollama_output: str,
                       ideal_output: str, score_before: float, genero: str,
                       tipo: str, example_id: str) -> None:
        """
        Construye y guarda un GeminiExample en la DB compartida.
        Import local de GeminiExample para evitar import circular en el
        top-level del módulo (infrastructure.gemini importa cosas pesadas).
        """
        from infrastructure.gemini import GeminiExample
        example = GeminiExample(
            id            = example_id,
            category      = category,
            input_context = input_context,
            ollama_output = ollama_output,
            ideal_output  = ideal_output,
            score_before  = score_before,
            score_after   = min(score_before + 2.5, 9.0),  # estimado, sin validación externa
            genero        = genero,
            tipo          = tipo,
            tags          = ["self_taught", genero],
        )
        self._db.add(example)


# ── Factory ───────────────────────────────────────────────────────────────────

_self_teacher_instance: Optional[SelfTeacher] = None


def get_self_teacher():
    """
    Singleton factory — reutiliza la MISMA GeminiExamplesDB que usa
    GeminiTeacher (mismo archivo en disco, mismo backup, mismo sistema
    de few-shots). Solo difiere el "profesor" que evalúa y el prefijo
    de categoría usado para guardar.
    """
    global _self_teacher_instance
    if _self_teacher_instance is None:
        from infrastructure.gemini import get_teacher
        gemini_teacher = get_teacher()
        _self_teacher_instance = SelfTeacher(gemini_teacher._db)
        logger.info("SelfTeacher inicializado — comparte almacenamiento con GeminiTeacher")
    return _self_teacher_instance
