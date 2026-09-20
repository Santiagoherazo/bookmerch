#!/usr/bin/env python3
"""
knowledge_sync.py — Motor de Backup/Restore del conocimiento de BookMerch
=========================================================================
Cubre TODO el "saber" de la aplicación:
  1. learned_styles/index.json  → metadatos + prompts de estilos aprendidos
  2. learned_styles/trends.json → tendencias custom (TrendsDB)
  3. MinIO bucket               → imágenes de referencia (style_references/<id>/*)

Puede ejecutarse:
  • Importado como módulo desde el router FastAPI (backup/restore desde el panel)
  • Como script standalone desde start.sh: python3 knowledge_sync.py auto
"""

from __future__ import annotations
import argparse
import datetime
import json
import logging
import os
import sys
import time
import zipfile
from io import BytesIO
from pathlib import Path

log = logging.getLogger("knowledge_sync")

# ── Configuración ─────────────────────────────────────────────────────────────
MINIO_ENDPOINT   = os.getenv("MINIO_ENDPOINT",   "minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "bookmerch")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "bookmerch123")
MINIO_BUCKET     = os.getenv("MINIO_BUCKET",     "bookmerch")
DATA_DIR         = Path(os.getenv("DATA_DIR",    "/app/uploads"))
BACKUP_DIR       = Path(os.getenv("BM_BACKUP_DIR", "/app/uploads/knowledge_backups"))
AUTO_KEEP        = int(os.getenv("BM_BACKUP_KEEP", "20"))
STYLE_REFS_PREFIX = "style_references/"

LEARNED_DIR = DATA_DIR / "learned_styles"
INDEX_PATH  = LEARNED_DIR / "index.json"
TRENDS_PATH = LEARNED_DIR / "trends.json"

# v58.2: Gemini Teacher — todo lo de aprendizaje vive en estos paths.
# Se incluyen en el backup como sección propia "gemini_teacher/" para
# mantener separación clara entre "estilos aprendidos manualmente"
# (learned_styles) y "ejemplos generados por Gemini Teacher" (gemini_teacher).
GEMINI_EXAMPLES_PATH = DATA_DIR / "gemini_examples.json"

# v48: Technical Brain — documentación técnica de producción (cerebro técnico).
# Persistencia: uploads/technical_docs/index.json + fuentes en
# uploads/technical_docs/<doc_id>/<source_filename> (mirror de StyleLearnerDB).
TECH_DOCS_DIR  = DATA_DIR / "technical_docs"
TECH_DOCS_INDEX = TECH_DOCS_DIR / "index.json"


# ── MinIO helpers ─────────────────────────────────────────────────────────────
def _minio_client():
    from minio import Minio
    return Minio(MINIO_ENDPOINT, access_key=MINIO_ACCESS_KEY,
                 secret_key=MINIO_SECRET_KEY, secure=False)


def _wait_for_minio(max_seconds: int = 30) -> bool:
    client = _minio_client()
    deadline = time.time() + max_seconds
    attempt = 0
    while time.time() < deadline:
        try:
            client.list_buckets()
            if attempt > 0:
                log.info("MinIO disponible.")
            return True
        except Exception:
            attempt += 1
            time.sleep(3)
    log.warning(f"MinIO no respondió en {max_seconds}s.")
    return False


def _ensure_bucket(client) -> None:
    if not client.bucket_exists(MINIO_BUCKET):
        client.make_bucket(MINIO_BUCKET)


def _list_minio_style_objects(client) -> list[str]:
    try:
        return [o.object_name for o in
                client.list_objects(MINIO_BUCKET, prefix=STYLE_REFS_PREFIX, recursive=True)]
    except Exception as e:
        log.warning(f"No se pudo listar MinIO: {e}")
        return []


def _load_index() -> dict:
    if INDEX_PATH.exists():
        try:
            return json.loads(INDEX_PATH.read_text())
        except Exception:
            pass
    return {}


def _load_trends() -> dict:
    if TRENDS_PATH.exists():
        try:
            return json.loads(TRENDS_PATH.read_text())
        except Exception:
            pass
    return {}


def _load_gemini_examples() -> dict:
    """
    v58.2: carga gemini_examples.json — los ejemplos de alta calidad que
    Gemini Teacher generó al evaluar y corregir las salidas de Ollama.
    Esto es "todo lo de aprendizaje" del sistema: si se pierde, Ollama
    vuelve a empezar de cero su curva de mejora por few-shot.
    """
    if GEMINI_EXAMPLES_PATH.exists():
        try:
            return json.loads(GEMINI_EXAMPLES_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning(f"Error leyendo gemini_examples.json: {e}")
    return {}


def _load_technical_docs() -> dict:
    """
    v48: carga technical_docs/index.json — los documentos técnicos de
    producción (estampado, color, prendas, tipografía) del cerebro técnico.
    """
    if TECH_DOCS_INDEX.exists():
        try:
            return json.loads(TECH_DOCS_INDEX.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning(f"Error leyendo technical_docs/index.json: {e}")
    return {}


def _collect_technical_doc_sources(tech_docs: dict) -> list[tuple[str, str, bytes]]:
    """Devuelve (doc_id, filename, data) para cada fuente existente bajo
    technical_docs/<doc_id>/."""
    sources: list[tuple[str, str, bytes]] = []
    for doc_id in tech_docs:
        src_name = tech_docs[doc_id].get("source_filename") or ""
        if not src_name:
            continue
        p = TECH_DOCS_DIR / doc_id / Path(src_name).name
        if p.exists():
            try:
                sources.append((doc_id, p.name, p.read_bytes()))
            except Exception as e:
                log.warning(f"No se pudo leer fuente de doc {doc_id}: {e}")
    return sources


# ── BACKUP ────────────────────────────────────────────────────────────────────
def create_backup(label: str = "manual") -> dict:
    """
    Crea un ZIP con todo el conocimiento.
    Retorna dict con info del backup creado.
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = f"bm_knowledge_{label}_"
    out_path = BACKUP_DIR / f"{prefix}{ts}.zip"

    index  = _load_index()
    trends = _load_trends()
    gemini_examples = _load_gemini_examples()  # v58.2
    tech_docs       = _load_technical_docs()    # v48: cerebro técnico
    tech_sources    = _collect_technical_doc_sources(tech_docs)

    minio_ok = False
    minio_objects: list[tuple[str, bytes]] = []

    try:
        client = _minio_client()
        obj_names = _list_minio_style_objects(client)
        for obj_name in obj_names:
            try:
                resp = client.get_object(MINIO_BUCKET, obj_name)
                data = resp.read()
                resp.close()
                resp.release_conn()
                minio_objects.append((obj_name, data))
            except Exception as e:
                log.warning(f"No se pudo descargar {obj_name}: {e}")
        minio_ok = True
    except Exception as e:
        log.warning(f"MinIO no disponible para backup: {e}")

    file_count = 0
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # v58.2: gemini_examples_count cuenta el total de ejemplos guardados
        # (la estructura es {"category:genero": [ejemplos...]})
        gemini_total = sum(len(v) for v in gemini_examples.values()) if gemini_examples else 0

        manifest = {
            "bookmerch_knowledge_backup": True,
            "version": "2.2",  # v48: bump por inclusión de Technical Brain
            "label": label,
            "created_at": datetime.datetime.now().isoformat(),
            "styles_count": len(index),
            "trends_count": len(_load_trends().get("trends", _load_trends())),
            "minio_objects_count": len(minio_objects),
            "minio_included": minio_ok,
            "gemini_teacher_examples_count": gemini_total,   # v58.2
            "gemini_teacher_categories": list(gemini_examples.keys()) if gemini_examples else [],
            "technical_docs_count": len(tech_docs),            # v48
            "technical_docs_sources_count": len(tech_sources), # v48
            "sections": {
                "learned_styles": "estilos de referencia subidos manualmente por el usuario",
                "gemini_teacher": "ejemplos de alta calidad generados por Gemini al evaluar Ollama",
                "technical_docs": "documentación técnica de producción (cerebro técnico)",
                "minio": "imágenes de referencia asociadas a estilos aprendidos",
            },
        }
        zf.writestr("BM_MANIFEST.json", json.dumps(manifest, indent=2, ensure_ascii=False))

        if index:
            zf.writestr("learned_styles/index.json",
                        json.dumps(index, indent=2, ensure_ascii=False))
            file_count += 1

        if trends:
            zf.writestr("learned_styles/trends.json",
                        json.dumps(trends, indent=2, ensure_ascii=False))
            file_count += 1

        # v58.2: Gemini Teacher — few-shot examples organizados por categoría.
        # Se guarda tanto el archivo completo como un desglose por categoría
        # para facilitar inspección manual del backup sin tener que parsear todo.
        if gemini_examples:
            zf.writestr(
                "gemini_teacher/examples_full.json",
                json.dumps(gemini_examples, indent=2, ensure_ascii=False)
            )
            file_count += 1

            # Desglose por categoría: gemini_teacher/by_category/generate_ideas_filosofia.json, etc.
            for key, examples_list in gemini_examples.items():
                safe_key = key.replace(":", "_").replace("/", "_").replace(" ", "_")
                zf.writestr(
                    f"gemini_teacher/by_category/{safe_key}.json",
                    json.dumps(examples_list, indent=2, ensure_ascii=False)
                )
                file_count += 1

            # Resumen legible de qué hay guardado
            summary_lines = [
                f"Gemini Teacher — {gemini_total} ejemplos totales en {len(gemini_examples)} categorías",
                "",
            ]
            for key, examples_list in sorted(gemini_examples.items(), key=lambda x: -len(x[1])):
                scores = [e.get("score_after", 0) for e in examples_list if isinstance(e, dict)]
                avg_score = sum(scores) / len(scores) if scores else 0
                summary_lines.append(f"  {key}: {len(examples_list)} ejemplos (score promedio: {avg_score:.1f})")
            zf.writestr("gemini_teacher/SUMMARY.txt", "\n".join(summary_lines))
            file_count += 1

        for obj_name, data in minio_objects:
            zf.writestr(f"minio/{obj_name}", data)
            file_count += 1

        # ── v48: Technical Brain (cerebro técnico) ──────────────────────
        # index.json + archivos fuente (PDF/TXT/MD originales).
        if tech_docs:
            zf.writestr(
                "technical_docs/index.json",
                json.dumps(tech_docs, indent=2, ensure_ascii=False)
            )
            file_count += 1
        for doc_id, src_name, data in tech_sources:
            zf.writestr(f"technical_docs/sources/{doc_id}/{src_name}", data)
            file_count += 1

    size_bytes = out_path.stat().st_size
    log.info(
        f"Backup creado: {out_path.name} ({size_bytes // 1024} KB) — "
        f"{len(index)} estilos, {gemini_total} ejemplos Gemini Teacher, "
        f"{len(tech_docs)} docs técnicos, {len(minio_objects)} imágenes"
    )

    # Rotar backups con mismo prefijo
    _rotate_backups(label)

    return {
        "filename": out_path.name,
        "path": str(out_path),
        "size_bytes": size_bytes,
        "styles_count": len(index),
        "minio_objects": len(minio_objects),
        "minio_included": minio_ok,
        "gemini_teacher_examples": gemini_total,   # v58.2
        "technical_docs": len(tech_docs),          # v48
        "created_at": manifest["created_at"],
        "label": label,
    }


def _rotate_backups(label: str):
    pattern = f"bm_knowledge_{label}_*.zip"
    backups = sorted(BACKUP_DIR.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[AUTO_KEEP:]:
        old.unlink()
        log.info(f"Backup antiguo eliminado: {old.name}")


# ── LIST BACKUPS ──────────────────────────────────────────────────────────────
def list_backups() -> list[dict]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    result = []
    for p in sorted(BACKUP_DIR.glob("bm_knowledge_*.zip"),
                    key=lambda x: x.stat().st_mtime, reverse=True):
        info = {
            "filename": p.name,
            "size_bytes": p.stat().st_size,
            "modified_at": datetime.datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
            "styles_count": 0,
            "minio_included": False,
            "label": "unknown",
        }
        try:
            with zipfile.ZipFile(p, "r") as zf:
                if "BM_MANIFEST.json" in zf.namelist():
                    m = json.loads(zf.read("BM_MANIFEST.json"))
                    info["styles_count"]  = m.get("styles_count", 0)
                    info["minio_included"] = m.get("minio_included", False)
                    info["created_at"]    = m.get("created_at", "")
                    info["label"]         = m.get("label", "unknown")
                # v48: conteo de docs técnicos — directo del zip (compat.) y del manifest
                info["technical_docs_count"] = m.get("technical_docs_count", 0) if (
                    "BM_MANIFEST.json" in zf.namelist()) else 0
        except Exception:
            pass
        result.append(info)
    return result


# ── VALIDACIÓN DE NOMBRES DE BACKUP ───────────────────────────────────────────
def _resolve_backup(filename: str) -> Path:
    """
    v62 (auditoría, P1): resuelve el path de un backup de forma SEGURA.
    Valida que el nombre no permita path-traversal ni archivos ajenos al
    patrón canónico `bm_knowledge_*.zip` (mismos criterios que el router).
    """
    if not isinstance(filename, str) or not filename:
        raise ValueError("Nombre de backup inválido")
    name = Path(filename).name.strip()
    if name != filename or name in (".", ".."):
        raise ValueError("Nombre de backup inválido")
    if not name.startswith("bm_knowledge_") or not name.endswith(".zip"):
        raise ValueError("Nombre de backup inválido")
    return BACKUP_DIR / name


# ── RESTORE ───────────────────────────────────────────────────────────────────
def restore_backup(filename: str, mode: str = "merge") -> dict:
    """
    Restaura un backup.
    mode: "merge" (no pisa existentes) | "overwrite" (reemplaza todo)
    """
    try:
        backup_path = _resolve_backup(filename)
    except ValueError:
        raise
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup no encontrado: {filename}")

    if not zipfile.is_zipfile(backup_path):
        raise ValueError("El archivo no es un ZIP válido")

    restored_styles = 0
    restored_images = 0
    restored_trends = 0
    restored_gemini_examples = 0  # v58.2
    warnings: list[str] = []

    with zipfile.ZipFile(backup_path, "r") as zf:
        names = zf.namelist()

        manifest = {}
        if "BM_MANIFEST.json" in names:
            manifest = json.loads(zf.read("BM_MANIFEST.json"))

        LEARNED_DIR.mkdir(parents=True, exist_ok=True)

        # ── index.json ──────────────────────────────────────────────────
        if "learned_styles/index.json" in names:
            backup_index = json.loads(zf.read("learned_styles/index.json"))
            if mode == "overwrite":
                INDEX_PATH.write_text(json.dumps(backup_index, indent=2, ensure_ascii=False))
                restored_styles = len(backup_index)
            else:
                existing = _load_index()
                new_count = 0
                for sid, style in backup_index.items():
                    if sid not in existing:
                        existing[sid] = style
                        new_count += 1
                INDEX_PATH.write_text(json.dumps(existing, indent=2, ensure_ascii=False))
                restored_styles = new_count

        # ── trends.json ──────────────────────────────────────────────────
        if "learned_styles/trends.json" in names:
            backup_trends = json.loads(zf.read("learned_styles/trends.json"))
            if mode == "overwrite":
                TRENDS_PATH.write_text(json.dumps(backup_trends, indent=2, ensure_ascii=False))
                bt = backup_trends.get("trends", backup_trends)
                restored_trends = len(bt)
            else:
                existing_t = _load_trends()
                bt = backup_trends.get("trends", backup_trends)
                et = existing_t.get("trends", existing_t)
                added = 0
                for tid, trend in bt.items():
                    if tid not in et:
                        et[tid] = trend
                        added += 1
                if "trends" in existing_t:
                    existing_t["trends"] = et
                else:
                    existing_t = et
                TRENDS_PATH.write_text(json.dumps(existing_t, indent=2, ensure_ascii=False))
                restored_trends = added

        # ── gemini_teacher/examples_full.json ──────────────────────────────
        # v58.2: restaura los ejemplos de Gemini Teacher. En modo "merge" se
        # combinan las categorías y, dentro de cada categoría, se evita duplicar
        # ejemplos por "id". En modo "overwrite" se reemplaza todo.
        if "gemini_teacher/examples_full.json" in names:
            try:
                backup_gemini = json.loads(zf.read("gemini_teacher/examples_full.json"))
                if mode == "overwrite":
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    GEMINI_EXAMPLES_PATH.write_text(
                        json.dumps(backup_gemini, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    restored_gemini_examples = sum(len(v) for v in backup_gemini.values())
                else:
                    existing_g = _load_gemini_examples()
                    added_g = 0
                    for category_key, examples_list in backup_gemini.items():
                        if category_key not in existing_g:
                            existing_g[category_key] = []
                        existing_ids = {
                            e.get("id") for e in existing_g[category_key]
                            if isinstance(e, dict)
                        }
                        for ex in examples_list:
                            if isinstance(ex, dict) and ex.get("id") not in existing_ids:
                                existing_g[category_key].append(ex)
                                existing_ids.add(ex.get("id"))
                                added_g += 1
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    GEMINI_EXAMPLES_PATH.write_text(
                        json.dumps(existing_g, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    restored_gemini_examples = added_g
            except Exception as e:
                warnings.append(f"Error restaurando Gemini Teacher: {e}")
                log.warning(f"Restore de gemini_teacher falló: {e}")
        elif any(n.startswith("gemini_teacher/") for n in names):
            warnings.append("Backup tiene carpeta gemini_teacher/ pero falta examples_full.json")

        # ── v48: technical_docs (cerebro técnico) ─────────────────────────
        restored_tech_docs = 0
        restored_tech_sources = 0
        if "technical_docs/index.json" in names:
            try:
                backup_tech = json.loads(zf.read("technical_docs/index.json"))
                existing_tech = _load_technical_docs()
                if mode == "overwrite":
                    merged_tech = dict(backup_tech)
                else:
                    merged_tech = {**dict(existing_tech), **dict(backup_tech)}
                TECH_DOCS_DIR.mkdir(parents=True, exist_ok=True)
                TECH_DOCS_INDEX.write_text(
                    json.dumps(merged_tech, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                restored_tech_docs = len(backup_tech)
            except Exception as e:
                warnings.append(f"Error restaurando technical_docs: {e}")
                log.warning(f"Restore de technical_docs falló: {e}")

        for zip_path in [n for n in names if n.startswith("technical_docs/sources/")]:
            try:
                rel = zip_path[len("technical_docs/sources/"):]
                doc_id, _, src_name = rel.partition("/")
                if not doc_id or not src_name:
                    continue
                target = TECH_DOCS_DIR / doc_id / Path(src_name).name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(zip_path))
                restored_tech_sources += 1
            except Exception as e:
                warnings.append(f"Error restaurando fuente {zip_path}: {e}")

        # ── MinIO images ──────────────────────────────────────────────────
        minio_files = [n for n in names if n.startswith("minio/")]
        if minio_files:
            try:
                client = _minio_client()
                _ensure_bucket(client)

                if mode == "overwrite":
                    existing_objs = _list_minio_style_objects(client)
                    if existing_objs:
                        from minio.deleteobjects import DeleteObject
                        list(client.remove_objects(MINIO_BUCKET,
                             [DeleteObject(o) for o in existing_objs]))

                for zip_path in minio_files:
                    object_name = zip_path[len("minio/"):]
                    if mode == "merge":
                        try:
                            client.stat_object(MINIO_BUCKET, object_name)
                            continue  # ya existe
                        except Exception:
                            pass
                    data = zf.read(zip_path)
                    suffix = Path(object_name).suffix.lower()
                    ct = "image/png" if suffix == ".png" else "image/jpeg"
                    client.put_object(MINIO_BUCKET, object_name,
                                      BytesIO(data), length=len(data), content_type=ct)
                    restored_images += 1
            except Exception as e:
                warnings.append(f"MinIO no disponible: {e}")
                log.warning(f"MinIO restore parcial: {e}")
        else:
            warnings.append("El backup no incluye imágenes de MinIO")

    return {
        "ok": True,
        "mode": mode,
        "restored_styles": restored_styles,
        "restored_images": restored_images,
        "restored_trends": restored_trends,
        "restored_gemini_examples": restored_gemini_examples,  # v58.2
        "restored_technical_docs": restored_tech_docs,      # v48
        "restored_technical_sources": restored_tech_sources, # v48
        "warnings": warnings,
        "manifest": manifest,
    }


# ── DELETE BACKUP ─────────────────────────────────────────────────────────────
def delete_backup(filename: str) -> bool:
    try:
        p = _resolve_backup(filename)
    except ValueError:
        return False
    if p.exists():
        p.unlink()
        return True
    return False


# ── STATUS ────────────────────────────────────────────────────────────────────
def get_status() -> dict:
    index  = _load_index()
    trends = _load_trends()
    td = trends.get("trends", trends)
    custom_trends = {k: v for k, v in td.items() if v.get("category") not in (None, "builtin")}

    # v58.2: estado de Gemini Teacher
    gemini_examples = _load_gemini_examples()
    gemini_total = sum(len(v) for v in gemini_examples.values()) if gemini_examples else 0

    # v48: estado del cerebro técnico
    tech_docs = _load_technical_docs()

    minio_status = {"available": False, "object_count": 0}
    try:
        client = _minio_client()
        objects = _list_minio_style_objects(client)
        minio_status = {"available": True, "object_count": len(objects)}
    except Exception as e:
        minio_status["error"] = str(e)

    backups = list_backups()

    return {
        "learned_styles": len(index),
        "custom_trends": len(custom_trends),
        "gemini_teacher_examples": gemini_total,            # v58.2
        "gemini_teacher_categories": len(gemini_examples),   # v58.2
        "technical_docs": len(tech_docs),                   # v48
        "minio": minio_status,
        "backups_count": len(backups),
        "latest_backup": backups[0] if backups else None,
    }


# ── AUTO (para start.sh) ──────────────────────────────────────────────────────
def auto_sync():
    """
    Lógica automática:
      1. Backup del estado actual (si hay algo)
      2. Si MinIO vacío y hay backup → restaura
    """
    try:
        index  = _load_index()
        trends = _load_trends()
        tech_docs = _load_technical_docs()  # v48

        if index or trends or tech_docs:
            create_backup(label="auto")
        else:
            log.info("Sin datos locales — backup omitido.")

        # Detectar si es instalación nueva
        if not index:
            backups = list_backups()
            if not backups:
                log.info("Instalación limpia sin backups previos.")
                return
            latest = backups[0]["filename"]
            log.info(f"Instalación nueva — restaurando: {latest}")
            result = restore_backup(latest, mode="merge")
            log.info(f"Auto-restore: {result['restored_styles']} estilos, "
                     f"{result['restored_images']} imágenes")
            return

        # Index existe, verificar MinIO
        try:
            client = _minio_client()
            existing = _list_minio_style_objects(client)
            if not existing:
                backups = list_backups()
                if backups:
                    log.info("MinIO vacío — restaurando imágenes desde backup")
                    restore_backup(backups[0]["filename"], mode="merge")
        except Exception as e:
            log.warning(f"No se pudo verificar MinIO: {e}")

    except Exception as e:
        log.error(f"Auto-sync error (no crítico): {e}")


# ── CLI ───────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="[knowledge_sync] %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("auto")
    sub.add_parser("backup")
    p_restore = sub.add_parser("restore")
    p_restore.add_argument("filename")
    p_restore.add_argument("--mode", choices=["merge", "overwrite"], default="merge")
    sub.add_parser("status")
    sub.add_parser("list")

    args = parser.parse_args()
    if args.cmd == "auto":
        auto_sync()
    elif args.cmd == "backup":
        r = create_backup("manual")
        print(json.dumps(r, indent=2))
    elif args.cmd == "restore":
        r = restore_backup(args.filename, args.mode)
        print(json.dumps(r, indent=2))
    elif args.cmd == "status":
        print(json.dumps(get_status(), indent=2))
    elif args.cmd == "list":
        print(json.dumps(list_backups(), indent=2, default=str))
    else:
        parser.print_help()
