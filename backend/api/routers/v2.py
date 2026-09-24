"""Router /api/v2 — CRITERIO offline (FASE 1, brain-v2 §3.1 Capa A).

Endpoints read-only de criterio + feedback humano de ideas:
  GET  /api/v2/ideas/criterio?book_id={id}   → score por idea (sin escribir nada)
  POST /api/v2/ideas/feedback                → like/dislike persistido en Postgres

Gate `V2_IDEA_SCORE` (config.Settings.v2_idea_score): en OFF los dos endpoints
responden 404 con detail claro → retrocompatible si se apaga el flag.
Errores en español y sin trazas (nunca se exponen stacktraces al cliente).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

import logging

from container import get_container, WebContainer as Container
from config import settings
from core.use_cases.idea_score import (
    UMBRAL_PARROTING,
    cumplimiento,
    creatividad,
    idea_score,
    parroting_score,
    reglas,
)
from core.use_cases.proposer_v2 import estadisticas_angulos

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["v2"])


def _gate() -> None:
    if not settings.v2_idea_score:
        raise HTTPException(
            status_code=404,
            detail="El criterio v2 (V2_IDEA_SCORE) está desactivado en este despliegue.",
        )


def _build_corpus(genero: str) -> list[dict]:
    """Corpus de parroting desde la ÚNICA fuente del runtime (gemini_examples.json)."""
    try:
        from infrastructure.gemini import GeminiExamplesDB
        db = GeminiExamplesDB(Path(settings.uploads_dir))
        return db.generate_idea_corpus(genero)
    except Exception as e:
        logger.warning(f"v2 criterio: corpus no disponible ({e}) — parroting en 0")
        return []


async def _load_book(c: Container, book_id: str):
    try:
        book = await c.get_book.execute_async(book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if book is None:
        raise HTTPException(status_code=404, detail=f"Libro no encontrado: {book_id}")
    return book


@router.get("/ideas/criterio")
async def ideas_criterio(book_id: str, c: Container = Depends(get_container)):
    """Score de criterio offline por idea + parroting vs el corpus curado.

    READ-ONLY: no borra ni modifica ideas. `parroting_bloqueado` solo marca.
    """
    _gate()
    book = await _load_book(c, book_id)
    genero = (book.analysis.genero if book.analysis else "") or ""
    corpus = _build_corpus(genero)

    items = []
    for idx, idea in enumerate(book.ideas):
        reg = reglas(idea)
        cum = cumplimiento(idea)
        cr = creatividad(idea)
        pt = parroting_score(idea, corpus)
        items.append({
            "idea_index": idx,
            "nombre": idea.nombre,
            "angulo": getattr(idea, "angulo", "") or "",
            "angulo_detail": getattr(idea, "angulo_detail", "") or "",
            "idea_score": idea_score(idea),
            "creatividad": round(cr, 3),
            "cumplimiento": round(cum, 3),
            "reglas": {str(k): v for k, v in reg.items()},
            "parroting": pt,
            "parroting_bloqueado": pt >= UMBRAL_PARROTING,
        })

    return {
        "book_id": book.id,
        "genero": genero,
        "corpus_examples": len(corpus),
        "total_ideas": len(items),
        "ideas": items,
        # FASE 2 proposer v2: métrica %SIN_ANGULO por libro — mide el efecto del
        # ángulo obligatorio (el proposer v2 ya deja de emitir ideas sin giro).
        "estadisticas": estadisticas_angulos(book.ideas),
    }


class IdeaFeedbackRequest(BaseModel):
    book_id: str = Field(..., min_length=1, description="book_id completo o prefijo")
    idea_index: int = Field(..., ge=0, description="índice de la idea en el libro")
    action: Literal["like", "dislike"]

    @field_validator("action", mode="before")
    @classmethod
    def _action_mensaje_espanol(cls, v):
        # D-F1-1: el 422 nativo de Literal sale en inglés — aquí se reemplaza
        # por un mensaje claro en español (igual que el resto de la API v2).
        if v not in ("like", "dislike"):
            raise ValueError("action debe ser 'like' o 'dislike'")
        return v


@router.post("/ideas/feedback", status_code=201)
async def ideas_feedback(body: IdeaFeedbackRequest, c: Container = Depends(get_container)):
    """Persiste el feedback humano sobre una idea (upsert por book+idea)."""
    _gate()
    book = await _load_book(c, body.book_id)
    if body.idea_index >= len(book.ideas):
        raise HTTPException(
            status_code=422,
            detail=(
                f"idea_index {body.idea_index} fuera de rango: el libro tiene "
                f"{len(book.ideas)} ideas."
            ),
        )
    try:
        counts = await c.feedback_repo.upsert_async(body.book_id, body.idea_index, body.action)
    except Exception:
        logger.exception("v2 feedback: error persistiendo like/dislike")
        raise HTTPException(status_code=500, detail="No se pudo guardar el feedback.")
    return {
        "book_id": body.book_id,
        "idea_index": body.idea_index,
        "action": body.action,
        "counts": counts,
    }


@router.get("/ideas/counts")
async def ideas_counts(book_id: str, c: Container = Depends(get_container)):
    """Conteo real like/dislike persistidos para el libro (read-only).

    Devuelve 200 con {"book_id", "counts": {"like": N, "dislike": M}}; 0/0 si
    el libro no tiene votos. Respeta el gate V2_IDEA_SCORE (404 si OFF).
    La UI lo usará para hidratar el contador real del servidor.
    """
    _gate()
    await _load_book(c, book_id)  # 404 en español si el libro no existe
    try:
        counts = await c.feedback_repo.counts_async(book_id)
    except Exception:
        logger.exception("v2 counts: error leyendo conteos")
        raise HTTPException(status_code=500, detail="No se pudieron leer los conteos.")
    return {"book_id": book_id, "counts": counts}