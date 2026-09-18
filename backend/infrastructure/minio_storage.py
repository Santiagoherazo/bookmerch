"""
MinIO Storage Adapter para BookMerch.
Gestiona subida y descarga de imágenes de referencia de estilos usando MinIO.
"""

from __future__ import annotations
import logging
import os
from io import BytesIO
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MINIO_ENDPOINT  = os.getenv("MINIO_ENDPOINT", "minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "bookmerch")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "bookmerch123")
MINIO_BUCKET    = os.getenv("MINIO_BUCKET", "bookmerch")


def _get_client():
    """Devuelve un cliente MinIO. Importación lazy para no romper si no está instalado."""
    from minio import Minio
    return Minio(
        MINIO_ENDPOINT,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=False,
    )


def ensure_bucket() -> bool:
    """
    Crea el bucket si no existe.
    v62 (auditoría, P1): ya NO aplica política pública de lectura — las
    imágenes se sirven a través del backend (con auth), no desde MinIO.
    Las URLs públicas (get_public_url) no tienen callers.
    Retorna True si MinIO está disponible, False si está caído.
    Llamar al arranque del backend — fallo no es crítico.
    """
    try:
        client = _get_client()
        if not client.bucket_exists(MINIO_BUCKET):
            client.make_bucket(MINIO_BUCKET)
            logger.info(f"Bucket '{MINIO_BUCKET}' creado.")
        else:
            logger.info(f"Bucket '{MINIO_BUCKET}' ya existe.")
        return True
    except Exception as e:
        logger.warning(
            f"MinIO no disponible en startup: {e}\n"
            f"  → Las imágenes generadas se servirán desde disco local (/outputs).\n"
            f"  → MinIO solo afecta a 'style references' (Skills). La generación funciona sin él."
        )
        return False


def is_available() -> bool:
    """Comprueba si MinIO está accesible. Usado en health checks."""
    try:
        client = _get_client()
        client.list_buckets()
        return True
    except Exception:
        return False


def upload_style_image(
    image_bytes: bytes,
    style_id: str,
    side: str,           # "frente" | "reverso" | "ref1" ...
    suffix: str = ".jpg",
) -> Optional[str]:
    """
    Sube una imagen de referencia de estilo a MinIO.
    Retorna la object_name (key) en el bucket, o None si falla.
    """
    try:
        client = _get_client()
        object_name = f"style_references/{style_id}/{side}{suffix}"
        content_type = "image/jpeg" if suffix.lower() in (".jpg", ".jpeg") else "image/png"
        client.put_object(
            MINIO_BUCKET,
            object_name,
            BytesIO(image_bytes),
            length=len(image_bytes),
            content_type=content_type,
        )
        logger.info(f"Imagen subida a MinIO: {object_name}")
        return object_name
    except Exception as e:
        logger.error(f"Error subiendo imagen a MinIO: {e}")
        return None


def get_style_image_bytes(object_name: str) -> Optional[bytes]:
    """Descarga una imagen de MinIO y retorna sus bytes. None si no existe."""
    try:
        client = _get_client()
        response = client.get_object(MINIO_BUCKET, object_name)
        data = response.read()
        response.close()
        response.release_conn()
        return data
    except Exception as e:
        logger.warning(f"Imagen no encontrada en MinIO ({object_name}): {e}")
        return None


def delete_style_images(style_id: str) -> None:
    """Elimina todas las imágenes de un estilo del bucket."""
    try:
        from minio.deleteobjects import DeleteObject
        client = _get_client()
        prefix = f"style_references/{style_id}/"
        objects = client.list_objects(MINIO_BUCKET, prefix=prefix)
        delete_list = [DeleteObject(obj.object_name) for obj in objects]
        if delete_list:
            errors = list(client.remove_objects(MINIO_BUCKET, iter(delete_list)))
            if errors:
                logger.warning(f"Errores al eliminar imágenes de {style_id}: {errors}")
            else:
                logger.info(f"Imágenes de estilo {style_id} eliminadas de MinIO.")
    except Exception as e:
        logger.error(f"Error eliminando imágenes de MinIO para estilo {style_id}: {e}")
