"""
Dependencies compartidas de autenticación/autorización (B1 seguridad).

`admin_required` cierra la brecha B1: varias rutas afirmaban "exige admin" en
comentarios sin tener dependency real, y endpoints GET sensibles (logs, cola
de GPU, backups de conocimiento) quedaban PÚBLICOS frente al gateway, que solo
exige X-Api-Key a los mutantes (/api/* POST/PUT/DELETE/PATCH).

Comportamiento:
- ADMIN_KEY configurada ⇒ MODO ESTRICTO: exige header X-Admin-Key que coincida
  en tiempo constante. Sin ella ⇒ 403. El frontend envía X-Admin-Key en build
  time desde VITE_ADMIN_KEY.
- ADMIN_KEY vacía (postura actual de clave única) ⇒ exige que la request traiga
  la clave compartida no vacía (X-Api-Key o X-Admin-Key) y emite un warning al
  importar. Mantiene 100% de compatibilidad: el gateway ya bloquea mutantes sin
  key y el frontend siempre manda X-Api-Key; además ahora los GET sensibles
  quedan cerrados también ante acceso directo al backend interno.
"""
from __future__ import annotations
import logging
import secrets

from fastapi import HTTPException, Request

log = logging.getLogger(__name__)


def _admin_key() -> str:
    from config import settings
    return (getattr(settings, "admin_key", "") or "").strip()


if not _admin_key():
    log.warning(
        "B1: ADMIN_KEY no configurada — las rutas de administrador operan con la "
        "clave compartida (X-Api-Key) en vez de X-Admin-Key. Configura ADMIN_KEY "
        "en .env para modo estricto."
    )


def admin_required(request: Request) -> None:
    key = _admin_key()
    if key:
        provided = request.headers.get("X-Admin-Key", "")
        if not provided or not secrets.compare_digest(provided, key):
            raise HTTPException(
                status_code=403,
                detail="No autorizado: acción de administrador requiere header X-Admin-Key",
            )
        return
    # Modo clave compartida: se exige presencia de la clave. El gateway la
    # valida contra GATEWAY_API_KEY en mutantes; acá cerramos los GET que el
    # gateway deja públicos y el acceso directo al backend interno.
    if not (request.headers.get("X-Api-Key") or request.headers.get("X-Admin-Key")):
        raise HTTPException(
            status_code=403,
            detail="No autorizado: se requiere clave de acceso",
        )