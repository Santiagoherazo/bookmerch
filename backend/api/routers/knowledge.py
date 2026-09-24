"""
API Router — Knowledge Backup/Restore
Permite gestionar el conocimiento aprendido (estilos + trends + imágenes MinIO)
desde el panel administrativo de BookMerch.
"""
from __future__ import annotations
import logging
from fastapi import APIRouter, HTTPException, UploadFile, File, Depends
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from pathlib import Path
import zipfile, io


log = logging.getLogger(__name__)
# FIX-AUDITORÍA: este router maneja backups/restore COMPLETOS de todo el
# conocimiento del sistema (estilos, trends, imágenes de todos los
# usuarios) y antes no tenía NINGUNA autenticación — cualquiera en la red
# podía descargar o restaurar el estado completo del sistema. `dependencies`
# a nivel de router lo aplica a todos los endpoints de una sola vez.
# B1: ahora la dependency es REAL (antes solo estaba el comentario).
from api.dependencies import admin_required
router = APIRouter(
    prefix="/api/knowledge", tags=["knowledge"],
    dependencies=[Depends(admin_required)],
)


def _sync():
    """Import lazy para no romper si knowledge_sync tiene problemas al arrancar."""
    import knowledge_sync
    return knowledge_sync


def _safe_backup_name(filename: str | None) -> str:
    """
    v62 (auditoría, P1): valida que un nombre de backup recibido del cliente
    NO permita path-traversal ni archivos fuera del patrón canónico
    `bm_knowledge_*.zip` (CREATE backup siempre genera ese prefijo).
    """
    if not filename:
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido")
    name = Path(filename).name.strip()
    if name != filename or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido")
    if not name.startswith("bm_knowledge_") or not name.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido")
    return name


# ── Status ────────────────────────────────────────────────────────────────────
@router.get("/status")
def knowledge_status():
    """Resumen del conocimiento actual: estilos, trends, MinIO y backups."""
    try:
        return _sync().get_status()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Backups: listar ───────────────────────────────────────────────────────────
@router.get("/backups")
def list_backups():
    """Lista todos los backups disponibles ordenados por fecha (más reciente primero)."""
    try:
        return {"backups": _sync().list_backups()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Backups: crear ────────────────────────────────────────────────────────────
class BackupRequest(BaseModel):
    label: str = "manual"

@router.post("/backups")
def create_backup(req: BackupRequest):
    """Crea un backup completo del conocimiento (estilos + trends + imágenes MinIO)."""
    try:
        result = _sync().create_backup(label=req.label)
        return {"ok": True, "backup": result}
    except Exception as e:
        log.exception("Error creando backup")
        raise HTTPException(status_code=500, detail=str(e))


# ── Backups: descargar ────────────────────────────────────────────────────────
@router.get("/backups/{filename}/download")
def download_backup(filename: str):
    """Descarga un archivo de backup como ZIP."""
    # Seguridad: solo nombres válidos de backup (sin path-traversal)
    safe_name = _safe_backup_name(filename)
    try:
        from knowledge_sync import BACKUP_DIR
    except Exception:
        raise HTTPException(status_code=500, detail="knowledge_sync no disponible")

    path = BACKUP_DIR / safe_name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Backup no encontrado")

    return FileResponse(
        path=str(path),
        filename=safe_name,
        media_type="application/zip",
    )


# ── Backups: subir y restaurar ────────────────────────────────────────────────
class RestoreRequest(BaseModel):
    filename: str
    mode: str = "merge"   # "merge" | "overwrite"

@router.post("/restore")
def restore_backup(req: RestoreRequest):
    """Restaura el conocimiento desde un backup existente en el servidor."""
    if req.mode not in ("merge", "overwrite"):
        raise HTTPException(status_code=400, detail="mode debe ser 'merge' o 'overwrite'")
    try:
        result = _sync().restore_backup(req.filename, req.mode)
        return result
    except ValueError:
        raise HTTPException(status_code=400, detail="Nombre de backup inválido")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Backup '{req.filename}' no encontrado")
    except Exception as e:
        log.exception("Error en restore")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/restore/upload")
async def restore_from_upload(
    file: UploadFile = File(...),
    mode: str = "merge",
):
    """
    Sube un archivo .zip de backup y lo restaura directamente.
    Útil para migrar desde otra máquina.
    """
    # Seguridad: validar nombre ANTES de escribir nada en disco
    safe_name = _safe_backup_name(file.filename)
    if mode not in ("merge", "overwrite"):
        raise HTTPException(status_code=400, detail="mode debe ser 'merge' o 'overwrite'")

    try:
        from knowledge_sync import BACKUP_DIR
    except Exception:
        raise HTTPException(status_code=500, detail="knowledge_sync no disponible")

    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise HTTPException(status_code=400, detail="El archivo no es un ZIP válido")

    dest = BACKUP_DIR / safe_name
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    log.info(f"Backup subido: {safe_name} ({len(content)//1024} KB)")

    try:
        result = _sync().restore_backup(safe_name, mode)
        return {**result, "uploaded_filename": safe_name}
    except Exception as e:
        log.exception("Error restaurando backup subido")
        raise HTTPException(status_code=500, detail=str(e))


# ── Backups: eliminar ─────────────────────────────────────────────────────────
@router.delete("/backups/{filename}")
def delete_backup(filename: str):
    """Elimina un backup del servidor."""
    safe_name = _safe_backup_name(filename)
    try:
        ok = _sync().delete_backup(safe_name)
        if not ok:
            raise HTTPException(status_code=404, detail="Backup no encontrado")
        return {"deleted": True, "filename": safe_name}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
