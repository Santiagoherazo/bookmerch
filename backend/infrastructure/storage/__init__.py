"""
Adaptador de almacenamiento local — implementa FileStoragePort.
Gestiona uploads y lectura de PDFs/TXT.

FIX v21:
  - Lectura de PDF en paralelo con ThreadPoolExecutor (hasta 4 workers)
  - Early-exit real cuando se alcanza MAX_CHARS (sin procesar chunks restantes)
  - gc.collect() solo en PDFs > 200 páginas (era > 100, demasiado agresivo)
  - Remoción del join innecesario de listas intermedias (uso de generador)
  - Logging de tiempo por fase para detectar cuellos de botella

FIX v58 — PDF Analyzer fixes:
  - MAX_CHARS subido de 15_000 a 60_000 (configurable via PDF_MAX_CHARS env var)
  - Sin límite de páginas: se procesan TODAS las páginas del PDF
  - _truncate con 5 fragmentos distribuidos uniformemente (era 3)
  - read_file valida texto vacío y alerta si el PDF es un escaneo
  - _read_pdf_fast con fallback OCR (pytesseract) para PDFs escaneados
  - Early-exit corregido: flag explícito para salir del loop exterior de lotes
"""

from __future__ import annotations
import gc
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from core.ports import FileStoragePort

logger = logging.getLogger(__name__)

# Número de workers para extracción paralela de páginas PDF
PDF_PARALLEL_WORKERS = int(os.getenv("PDF_PARALLEL_WORKERS", "4"))

# Límite de caracteres que se envían al LLM (configurable)
PDF_MAX_CHARS = int(os.getenv("PDF_MAX_CHARS", "60000"))


class LocalFileStorageAdapter(FileStoragePort):
    def __init__(self, uploads_dir: Path, max_pdf_pages: int | None = None, outputs_dir: Path | None = None):
        self._uploads_dir   = uploads_dir
        # FIX v58: max_pdf_pages ignorado — se procesan TODAS las páginas.
        # El parámetro se mantiene en la firma para retrocompatibilidad.
        if max_pdf_pages is not None:
            logger.debug(
                f"max_pdf_pages={max_pdf_pages} ignorado (v58): "
                "se procesan todas las páginas del PDF."
            )
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        # FIX BUG-NEW-5: usar outputs_dir explícito si se provee; inferir solo como fallback
        self._outputs_dir = outputs_dir if outputs_dir is not None else (uploads_dir.parent / "outputs")
        self._outputs_dir.mkdir(parents=True, exist_ok=True)

    def save_upload(self, content: bytes, filename: str, book_id: str) -> str:
        # FIX v62 (auditoría, P0): sanitizar el nombre de archivo para prevenir
        # path traversal. El filename viene del cliente (UploadFile) y antes se
        # concatenaba directo: "../../etc/passwd" habría escrito fuera del
        # directorio de uploads. Solo se conserva el basename y se valida el
        # book_id (debe ser un token simple, nunca un path).
        import re as _re
        if not _re.fullmatch(r"[A-Za-z0-9_-]+", book_id):
            raise ValueError(f"book_id inválido: {book_id!r}")
        safe_name = Path(filename).name.strip().replace("\x00", "")
        if not safe_name or safe_name in (".", ".."):
            raise ValueError(f"Nombre de archivo inválido: {filename!r}")
        dest = self._uploads_dir / book_id / safe_name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return str(dest)

    def read_file(self, path: str) -> str:
        p = Path(path)
        if p.suffix.lower() == ".txt":
            text = p.read_text(encoding="utf-8", errors="ignore")
        else:
            text = self._read_pdf_fast(p)

        # FIX v58: validar que se extrajo texto útil
        if not text.strip() or text.startswith("[Error"):
            logger.error(
                f"PDF sin texto extraíble: {path} — "
                f"posible escaneo o PDF corrupto. "
                f"Resultado: {text[:120]!r}"
            )
            if not text.strip():
                return (
                    "[Error: el PDF no contiene texto extraíble. "
                    "Si es un escaneo o imagen, conviértelo a PDF con capa de texto "
                    "(usando Adobe Acrobat, Google Drive u OCR) antes de subirlo.]"
                )

        return self._truncate(text)

    def save_bytes(self, filename: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """
        Guarda bytes en outputs_dir. filename puede incluir subdirectorios.
        Retorna la ruta relativa respecto a outputs_dir (para guardar en DB).
        """
        dest = self._outputs_dir / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        logger.debug(f"save_bytes: {dest} ({len(data)} bytes, {content_type})")
        return filename

    def save_file(self, src_path: str, dest_filename: str) -> str:
        """
        Copia src_path a outputs_dir/dest_filename.
        Retorna la ruta relativa respecto a outputs_dir.
        """
        import shutil
        dest = self._outputs_dir / dest_filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest)
        logger.debug(f"save_file: {src_path} → {dest}")
        return dest_filename

    # ── Lectura en paralelo ────────────────────────────────────────────────

    def _read_pdf_fast(self, path: Path) -> str:
        """
        Extrae texto de TODAS las páginas del PDF en paralelo.

        FIX v58:
        - Sin límite de páginas: procesa el PDF completo
        - Early-exit cuando se acumulan PDF_MAX_CHARS (para no saturar memoria)
        - Fallback OCR con pytesseract si pypdf devuelve texto vacío
        - Early-exit corregido con flag explícito
        """
        try:
            from pypdf import PdfReader
        except ImportError:
            from PyPDF2 import PdfReader  # fallback

        MAX_CHARS = PDF_MAX_CHARS
        t_start   = time.monotonic()

        try:
            reader    = PdfReader(str(path))
            total_pgs = len(reader.pages)
            # FIX v58: sin límite de páginas
            logger.info(
                f"PDF: {total_pgs} páginas totales — procesando TODAS "
                f"— workers={PDF_PARALLEL_WORKERS} — MAX_CHARS={MAX_CHARS:,}"
            )
        except Exception as e:
            logger.error(f"Error abriendo PDF {path}: {e}")
            return f"[Error abriendo PDF: {e}]"

        # Función de extracción de una sola página (ejecutada en thread)
        def _extract_page(pg_idx: int) -> tuple[int, str]:
            try:
                return pg_idx, reader.pages[pg_idx].extract_text() or ""
            except Exception as ex:
                logger.warning(f"  Página {pg_idx} falló: {ex} — omitiendo")
                return pg_idx, ""

        results: dict[int, str] = {}
        total_chars = 0
        early_exit  = False  # FIX v58: flag explícito para salir del loop exterior

        with ThreadPoolExecutor(max_workers=PDF_PARALLEL_WORKERS) as pool:
            BATCH = PDF_PARALLEL_WORKERS * 2
            for batch_start in range(0, total_pgs, BATCH):
                if early_exit:
                    break
                batch_end = min(batch_start + BATCH, total_pgs)
                futures   = {
                    pool.submit(_extract_page, i): i
                    for i in range(batch_start, batch_end)
                }
                for fut in as_completed(futures):
                    pg_idx, page_text = fut.result()
                    results[pg_idx]   = page_text
                    total_chars      += len(page_text)

                if total_chars >= MAX_CHARS:
                    logger.info(
                        f"  Early-exit: {MAX_CHARS:,} chars alcanzados "
                        f"en lote {batch_start}-{batch_end} "
                        f"(página ~{batch_end}/{total_pgs})"
                    )
                    for f in futures:
                        f.cancel()
                    early_exit = True

        # Reconstruir en orden de páginas
        text = "\n".join(results[i] for i in sorted(results))

        elapsed = time.monotonic() - t_start
        logger.info(
            f"PDF extraído: {len(text):,} chars de {len(results)}/{total_pgs} páginas "
            f"en {elapsed:.2f}s"
        )

        # FIX v58: si pypdf no extrajo nada (PDF escaneado), intentar OCR
        if not text.strip():
            logger.warning(
                f"pypdf no extrajo texto de {path.name} — "
                f"intentando OCR con pytesseract..."
            )
            text = self._ocr_fallback(path, total_pgs)

        # gc en PDFs grandes donde el reader acumula mucho
        if total_pgs > 200:
            del reader
            gc.collect()

        return text

    def _ocr_fallback(self, path: Path, total_pages: int) -> str:
        """
        FIX v58: OCR de último recurso para PDFs escaneados.
        Requiere pytesseract + pdf2image + poppler instalados.
        Procesa todas las páginas (limitado por PDF_MAX_CHARS, no por cantidad).
        """
        try:
            from pdf2image import convert_from_path
            import pytesseract
        except ImportError:
            logger.warning(
                "OCR no disponible: instala 'pytesseract' y 'pdf2image' "
                "(+ poppler-utils en el sistema) para soporte de PDFs escaneados."
            )
            return ""

        logger.info(f"OCR: procesando {total_pages} páginas de {path.name}...")
        t0 = time.monotonic()

        try:
            images = convert_from_path(str(path), dpi=200)
        except Exception as e:
            logger.error(f"OCR: convert_from_path falló: {e}")
            return ""

        texts      = []
        acc_chars  = 0
        MAX_CHARS  = PDF_MAX_CHARS

        for i, img in enumerate(images):
            try:
                page_text  = pytesseract.image_to_string(img, lang="spa+eng")
                texts.append(page_text)
                acc_chars += len(page_text)
                logger.debug(f"  OCR página {i+1}: {len(page_text)} chars")
                if acc_chars >= MAX_CHARS:
                    logger.info(f"  OCR early-exit: {MAX_CHARS:,} chars en página {i+1}/{total_pages}")
                    break
            except Exception as e:
                logger.warning(f"  OCR página {i+1} falló: {e}")

        result  = "\n".join(texts)
        elapsed = time.monotonic() - t0
        logger.info(
            f"OCR completado: {len(result):,} chars de {len(texts)}/{total_pages} páginas "
            f"en {elapsed:.2f}s"
        )
        return result

    @staticmethod
    def _truncate(text: str, max_chars: int = PDF_MAX_CHARS) -> str:
        """
        FIX v58: extrae 5 fragmentos distribuidos uniformemente en lugar de 3.
        Reduce la probabilidad de perder capítulos intermedios importantes.
        Los fragmentos cubren: inicio, 25%, 50%, 75% y final del texto.
        """
        if len(text) <= max_chars:
            return text

        frag   = max_chars // 5
        length = len(text)

        anchors = [
            0,
            length // 4,
            length // 2,
            (length * 3) // 4,
            length - frag,
        ]

        parts = []
        for anchor in anchors:
            start = max(0, anchor)
            end   = min(length, start + frag)
            parts.append(text[start:end])

        return "\n\n[...]\n\n".join(parts)
