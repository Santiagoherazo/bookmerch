"""
API Router — Technical Brain (documentación técnica de producción).
Endpoints para subir documentación de moda/estampado (PDF/TXT/MD), analizarla
con Ollama y consultar el conocimiento que el cerebro técnico inyecta en
generate_ideas / refine_prompt.

Patrón: mirror de api/routers/skills.py — DB en uploads/ (TechnicalDocsDB),
con read-modify-write que soporta los 2 uvicorn workers.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Response
from pydantic import BaseModel

from infrastructure.technical_brain import (
    TechnicalDocsDB,
    analyze_technical_doc,
    extract_doc_text,
    match_docs_to_idea,
    match_docs_to_analysis,
)

router = APIRouter(prefix="/api/technical-docs", tags=["technical-docs"])

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/uploads"))
_db = TechnicalDocsDB(DATA_DIR)


def _strip_doc_for_response(doc) -> dict:
    knowledge = doc.get("knowledge") or {}
    rules = knowledge.get("rules") if isinstance(knowledge, dict) else None
    return {
        "id":               doc.get("id"),
        "title":            doc.get("title"),
        "source_filename":  doc.get("source_filename"),
        "category":         doc.get("category"),
        "size_bytes":       doc.get("size_bytes"),
        "status":           doc.get("status"),
        "extraction_error": doc.get("extraction_error", ""),
        "summary":          doc.get("summary", ""),
        "created_at":       doc.get("created_at"),
        "rules_count":      len(rules) if isinstance(rules, list) else 0,
        "knowledge":        knowledge,
    }


def _source_media_type(filename: str) -> str:
    if filename.lower().endswith(".pdf"):
        return "application/pdf"
    return "text/plain; charset=utf-8"


# ── CRUD ──────────────────────────────────────────────────────────────────

@router.get("/")
def list_docs():
    """Lista todos los documentos técnicos subidos (sin el knowledge completo)."""
    docs = _db.list_docs()
    return {
        "total": len(docs),
        "docs":  [
            {
                **_strip_doc_for_response(d),
                "content_hash":     d.get("content_hash", ""),
            }
            for d in docs
        ],
    }


@router.get("/{doc_id}")
def get_doc(doc_id: str):
    """Detalle de un documento, incluyendo el knowledge estructurado extraído."""
    doc = _db.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento técnico no encontrado")
    return {"doc": _strip_doc_for_response(doc)}


@router.get("/{doc_id}/source")
def get_doc_source(doc_id: str):
    """Sirve el archivo fuente del documento técnico (PDF/TXT/MD)."""
    doc = _db.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento técnico no encontrado")
    p = _db.source_path(doc_id)
    if not p:
        raise HTTPException(status_code=404, detail="Archivo fuente no disponible")
    return Response(
        content=p.read_bytes(),
        media_type=_source_media_type(p.name),
        headers={"Content-Disposition": f'attachment; filename="{p.name}"'},
    )


PREVIEW_MAX_CHARS = 40_000


def _build_text_preview(text: str) -> str:
    """Preview del texto extraído, acotado.

    Corta por párrafo para no partir una frase y avisa cuánto se omitió, así
    nadie cree que está viendo el documento entero.
    """
    text = (text or "").strip()
    if len(text) <= PREVIEW_MAX_CHARS:
        return text
    cut = text.rfind("\n", 0, PREVIEW_MAX_CHARS)
    if cut < PREVIEW_MAX_CHARS // 2:
        cut = PREVIEW_MAX_CHARS
    return (
        text[:cut].rstrip()
        + f"\n\n[… {len(text) - cut:,} caracteres más. "
        + f"El documento tiene {len(text):,} caracteres en total. …]"
    )


@router.get("/{doc_id}/preview")
def get_doc_preview(doc_id: str):
    """Texto extraído del documento (acotado) para el panel 'ver fuente'.

    Antes 'ver fuente' pegaba un GET a /source, que devuelve el PDF binario
    completo: 76 MB en una request, sin Range, y el browser los pasaba por
    res.text(). La página se quedaba pensando.
    """
    doc = _db.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento técnico no encontrado")
    preview = doc.get("text_preview")
    if not preview:
        total = doc.get("text_chars") or 0
        if total:
            return {"doc_id": doc_id, "text": "", "truncated": True, "total_chars": total,
                    "note": "Este documento se subió antes de guardar el preview de texto."}
        raise HTTPException(
            status_code=404,
            detail="Este documento no tiene texto extraído (¿es un PDF escaneado?)",
        )
    return {
        "doc_id":      doc_id,
        "text":        preview,
        "truncated":   len(preview) >= PREVIEW_MAX_CHARS,
        "total_chars": doc.get("text_chars") or len(preview),
    }


@router.delete("/{doc_id}")
def delete_doc(doc_id: str):
    """Elimina un documento técnico (registro + archivo fuente)."""
    if not _db.delete_doc(doc_id):
        raise HTTPException(status_code=404, detail="Documento técnico no encontrado")
    return {"deleted": True, "doc_id": doc_id}


# ── Subida + análisis ─────────────────────────────────────────────────────

@router.post("/upload")
async def upload_doc(
    file: UploadFile = File(...),
    title: str = Form(default=""),
):
    """
    Sube un documento técnico (PDF/TXT/MD), extrae su texto, lo analiza con
    Ollama y lo persiste en uploads/technical_docs/ + index.json.

    - Si el documento ya fue analizado (mismo hash), devuelve el existente.
    - Si la extracción falla (PDF escaneado sin texto), se guarda el registro
      con status='extraction_error' y la API responde 400 con el motivo.
    - El análisis con Ollama puede tardar hasta ~180s.
    """
    filename = file.filename or "doc"
    data = await file.read()
    content_hash = hashlib.sha256(data).hexdigest()

    existing = _db.get_doc_by_hash(content_hash)
    if existing and existing.get("status") == "analyzed":
        return {
            "doc_id": existing["id"],
            "doc":    _strip_doc_for_response(existing),
            "message": "Ese documento ya fue analizado — reutilizado",
        }

    title = title.strip() or Path(filename).stem or "Documento técnico"

    try:
        text = extract_doc_text(data, filename)
    except ValueError as e:
        # Guardar registro con el error para visibilidad en la UI.
        doc_id = _db.save_doc({
            "title":            title,
            "source_filename":  filename,
            "category":         "general",
            "size_bytes":       len(data),
            "status":           "extraction_error",
            "extraction_error": str(e),
            "summary":          "",
            "knowledge":        {},
            "content_hash":     content_hash,
        })
        _db.save_source(doc_id, filename, data)
        raise HTTPException(status_code=400, detail=f"{e} (registrado con id {doc_id})")

    doc_id = _db.save_doc({
        "title":            title,
        "source_filename":  filename,
        "category":         "general",
        "size_bytes":       len(data),
        "status":           "extracting",
        "extraction_error": "",
        "summary":          "",
        "knowledge":        {},
        "content_hash":     content_hash,
    })
    _db.save_source(doc_id, filename, data)

    knowledge = await analyze_technical_doc(text, title=title)

    # v73.6 — "ver fuente" no puede servir el PDF crudo: son 76 MB de binario
    # que el browser baja entero y el frontend convierte con res.text(), que
    # cuelga la página. Guardamos un preview del texto REAL que se analizando
    # (ya lo tenemos en memoria acá, no cuesta re-extraer).
    preview = _build_text_preview(text)

    if knowledge:
        _db.save_doc({
            "id":               doc_id,
            "title":            title,
            "source_filename":  filename,
            "category":         knowledge.get("categoria", "general"),
            "size_bytes":       len(data),
            "status":           "analyzed",
            "extraction_error": "",
            "summary":          knowledge.get("summary", ""),
            "knowledge":        knowledge,
            "content_hash":     content_hash,
            "text_preview":     preview,
            "text_chars":       len(text),
        })
    else:
        _db.save_doc({
            "id":               doc_id,
            "title":            title,
            "source_filename":  filename,
            "category":         "general",
            "size_bytes":       len(data),
            "status":           "failed",
            "extraction_error": "El análisis LLM no devolvió JSON válido",
            "summary":          "",
            "knowledge":        {},
            "content_hash":     content_hash,
            "text_preview":     preview,
            "text_chars":       len(text),
        })

    doc = _db.get_doc(doc_id)
    return {
        "doc_id": doc_id,
        "doc":    _strip_doc_for_response(doc),
        "message": (
            f"Documento analizado ({len(knowledge.get('rules', []))} reglas extraídas)"
            if knowledge else
            "Documento guardado pero el análisis falló (status='failed')"
        ),
    }


# ── Matching (transparencia: qué doc usaría el cerebro técnico) ───────────

class TechMatchRequest(BaseModel):
    """Contexto de matching: idea (pre-refine) o analysis (pre-ideas)."""
    idea:     dict | None = None
    analysis: dict | None = None
    garment:  str = ""
    top_n:    int = 3


@router.post("/match")
def match_docs(req: TechMatchRequest):
    """
    Devuelve qué documentos técnicos matchearía el cerebro y el score.
    Si llega `analysis` → pre-generación de ideas.
    Si llega `idea` (recomendado con `garment`) → pre-refine del prompt.
    """
    docs = _db.list_docs()
    if not docs:
        return {"matches": [], "total_docs": 0, "message": "No hay documentos técnicos subidos"}

    if req.idea:
        matches = match_docs_to_idea(
            req.idea, docs, garment=req.garment, top_n=max(1, min(req.top_n, 6))
        )
    else:
        matches = match_docs_to_analysis(
            req.analysis or {}, docs, top_n=max(1, min(req.top_n, 6))
        )

    return {
        "matches": [
            {
                "doc_id":         m["doc_id"],
                "title":          m["title"],
                "category":       m["category"],
                "score":          m["score"],
                "matched_topics": m["matched_topics"],
            }
            for m in matches
        ],
        "total_docs": len(docs),
    }