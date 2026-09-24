"""
BookMerch — Capa de validación de respuestas LLM.

Problema raíz: Ollama a veces devuelve JSON truncado, malformado, o
wrapeado en markdown (```json ... ```) especialmente con payloads grandes
(generate_ideas solicita 15 ideas con max_tokens=4000).

Este módulo provee:
  - LlmResponseValidator: valida y repara JSON con hasta N reintentos
  - @validated_llm_call: decorador para métodos async que llaman a _chat()

Estrategias de reparación (en orden):
  1. Strip de fences markdown (```json ... ```)
  2. Extracción regex del primer array/objeto JSON válido
  3. Reparación de JSON truncado (cierre de brackets/braces faltantes)
  4. Reintento con prompt simplificado si todo falla
"""

from __future__ import annotations
import json
import re
import logging
from typing import Any, Callable, Awaitable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Número máximo de reintentos de parseo / reintento a Ollama
LLM_PARSE_RETRIES = int(__import__("os").getenv("LLM_PARSE_RETRIES", "3"))


class LlmResponseValidator:
    """
    Valida, repara y reintenta respuestas JSON de un LLM.

    Uso:
        validator = LlmResponseValidator(chat_fn=self._chat)
        data = await validator.call_with_validation(
            prompt=...,
            expected_type=list,  # list o dict
            max_retries=3,
        )
    """

    def __init__(self, chat_fn: Callable[[str, int, int], Awaitable[str]]):
        """
        chat_fn: función async (prompt: str, max_tokens: int, num_ctx: int) -> str
        """
        self._chat = chat_fn

    # ── Reparación de JSON ─────────────────────────────────────────────────

    @staticmethod
    def _strip_markdown_fences(raw: str) -> str:
        """Remueve ```json ... ``` y ``` ... ```."""
        raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        raw = re.sub(r"\s*```\s*$", "", raw)
        return raw.strip()

    @staticmethod
    def _extract_json_block(raw: str, expected_type: type) -> str | None:
        """
        Extrae el primer bloque JSON válido del tipo esperado.
        expected_type: list → busca [...], dict → busca {...}
        """
        if expected_type is list:
            pattern = r"\[[\s\S]*\]"
        else:
            pattern = r"\{[\s\S]*\}"
        m = re.search(pattern, raw)
        return m.group() if m else None

    @staticmethod
    def _repair_truncated_json(raw: str, expected_type: type) -> str:
        """
        Intenta cerrar un JSON truncado añadiendo brackets/braces faltantes.
        Estrategia: truncar en el último objeto/item completo y cerrar.
        """
        # Encontrar la posición del último ',' o '}' válido
        # para arrays de objetos (el caso más común: lista de ideas)
        if expected_type is list:
            # Buscar el último '}' antes del truncamiento
            last_brace = raw.rfind("}")
            if last_brace == -1:
                return raw
            truncated = raw[:last_brace + 1]
            # Añadir cierre del array si falta
            if not truncated.rstrip().endswith("]"):
                truncated += "\n]"
            return truncated
        else:
            # Para dicts: cerrar llaves abiertas
            open_braces = raw.count("{") - raw.count("}")
            if open_braces > 0:
                return raw + "}" * open_braces
            return raw

    def _try_parse(self, raw: str, expected_type: type) -> Any | None:
        """
        Intenta parsear `raw` aplicando todas las estrategias de reparación.
        Retorna el objeto parseado o None si todo falla.
        """
        # 1. Intentar directo
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, expected_type):
                return parsed
        except json.JSONDecodeError:
            pass

        # 2. Strip markdown fences
        cleaned = self._strip_markdown_fences(raw)
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, expected_type):
                logger.debug("JSON parseado tras strip de markdown fences")
                return parsed
        except json.JSONDecodeError:
            pass

        # 3. Extracción regex del bloque JSON
        block = self._extract_json_block(cleaned, expected_type)
        if block:
            try:
                parsed = json.loads(block)
                if isinstance(parsed, expected_type):
                    logger.debug("JSON parseado via extracción regex")
                    return parsed
            except json.JSONDecodeError:
                pass

            # 4. Reparar truncamiento en el bloque extraído
            repaired = self._repair_truncated_json(block, expected_type)
            try:
                parsed = json.loads(repaired)
                if isinstance(parsed, expected_type):
                    logger.debug("JSON parseado tras reparación de truncamiento")
                    return parsed
            except json.JSONDecodeError:
                pass

        logger.warning(f"_try_parse falló — raw (primeros 300 chars): {raw[:300]}")
        return None

    # ── Llamada con validación y reintentos ───────────────────────────────

    async def call_with_validation(
        self,
        prompt: str,
        expected_type: type,
        max_tokens: int = 2000,
        max_retries: int = LLM_PARSE_RETRIES,
        retry_suffix: str = "",
        num_ctx: int = 2048,  # BUG-2 FIX: propagado desde el caller hasta _chat()
        temperature: float = 0.7,  # FIX BUG-NEW-10: temperatura configurable por tarea
        system: str | None = None,  # v59: system prompt por tarea (neutral para análisis, por tono para creatividad)
        model: str | None = None,  # FASE 2: modelo para el paso proposer (OLLAMA_PROPOSER_MODEL)
    ) -> Any:
        """
        Llama a _chat() y valida la respuesta JSON.
        Si falla, reintenta hasta max_retries veces con un sufijo en el prompt.

        retry_suffix: texto extra que se agrega al prompt en el 2do reintento.
        Si no se especifica, usa el sufijo genérico de "JSON puro sin markdown".

        Retorna el objeto parseado (list o dict).
        Lanza ValueError si todos los reintentos fallan.
        """
        if not retry_suffix:
            retry_suffix = (
                "\n\nIMPORTANTE: Responde ÚNICAMENTE con JSON válido y completo. "
                "Sin texto introductorio, sin markdown, sin comentarios. "
                f"El JSON debe ser un {'array []' if expected_type is list else 'objeto {}'} completo."
            )

        last_raw = ""
        for attempt in range(1, max_retries + 1):
            current_prompt = prompt if attempt == 1 else (prompt + retry_suffix)
            try:
                raw = await self._chat(current_prompt, max_tokens, num_ctx, temperature, system=system, model=model)
                last_raw = raw
            except Exception as e:
                logger.warning(f"  _chat falló en intento {attempt}: {type(e).__name__}: {e}")
                if attempt == max_retries:
                    raise
                continue

            parsed = self._try_parse(raw, expected_type)
            if parsed is not None:
                if attempt > 1:
                    logger.info(f"  JSON válido obtenido en intento {attempt}")
                return parsed

            logger.warning(
                f"  Intento {attempt}/{max_retries}: JSON inválido o tipo incorrecto "
                f"(esperado {expected_type.__name__}) — reintentando..."
            )

        # Último intento: intentar extraer lo que sea para no devolver vacío
        partial = self._try_parse(last_raw, expected_type)
        if partial is not None:
            logger.warning("  Usando resultado parcial del último intento")
            return partial

        raise ValueError(
            f"Ollama no devolvió JSON {expected_type.__name__} válido "
            f"tras {max_retries} intentos. "
            f"Última respuesta (300 chars): {last_raw[:300]}"
        )


# ── Función de conveniencia ───────────────────────────────────────────────

def make_validator(chat_fn: Callable) -> LlmResponseValidator:
    """Crea un LlmResponseValidator listo para usar."""
    return LlmResponseValidator(chat_fn=chat_fn)
