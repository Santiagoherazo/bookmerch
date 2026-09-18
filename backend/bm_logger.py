#!/usr/bin/env python3
"""
BookMerch — Logger centralizado para downloader y worker.

Características:
  - IDs de sesión únicos (SESSION_ID) para rastrear cada ejecución
  - IDs de paso (STEP_ID) dentro de cada fase para localizar errores exactos
  - Niveles: DEBUG | INFO | OK | WARN | ERROR | CRITICAL
  - Tee a stdout + archivo rotado /logs/bookmerch_downloader.log
  - Stack traces completos en ERROR/CRITICAL (sin errores silenciosos)
  - Métricas de tiempo por paso (duración en ms/s)
  - Contexto extra en cada línea: fase, paso, duración
  - Thread-safe con lock interno
  - Integración opcional con Redis para estado en tiempo real
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional


# ── Constantes de nivel (internos) ───────────────────────────────────────

LEVEL_DEBUG    = 10
LEVEL_INFO     = 20
LEVEL_OK       = 25   # nivel custom: operación completada con éxito
LEVEL_WARN     = 30
LEVEL_ERROR    = 40
LEVEL_CRITICAL = 50

_LEVEL_NAMES = {
    LEVEL_DEBUG:    "DEBUG",
    LEVEL_INFO:     "INFO ",
    LEVEL_OK:       "OK   ",
    LEVEL_WARN:     "WARN ",
    LEVEL_ERROR:    "ERROR",
    LEVEL_CRITICAL: "CRIT ",
}

_LEVEL_ICONS = {
    LEVEL_DEBUG:    "·",
    LEVEL_INFO:     "→",
    LEVEL_OK:       "✓",
    LEVEL_WARN:     "⚠",
    LEVEL_ERROR:    "✗",
    LEVEL_CRITICAL: "☠",
}

# Colores ANSI para stdout (se desactivan si no es tty o WIN32 sin soporte)
_USE_COLOR = sys.stdout.isatty() and sys.platform != "win32"
_COLORS = {
    LEVEL_DEBUG:    "\033[90m",      # gris
    LEVEL_INFO:     "\033[0m",       # normal
    LEVEL_OK:       "\033[32m",      # verde
    LEVEL_WARN:     "\033[33m",      # amarillo
    LEVEL_ERROR:    "\033[31m",      # rojo
    LEVEL_CRITICAL: "\033[1;31m",    # rojo bold
}
_RESET = "\033[0m"


# ── Clase principal ───────────────────────────────────────────────────────

class BookMerchLogger:
    """
    Logger de sesión con IDs, fases, pasos y archivos de log.

    Uso básico:
        logger = BookMerchLogger("downloader")
        logger.phase("FASE 1 — Ollama")
        with logger.step("pull_model"):
            logger.info("Iniciando pull...")
            ...
            logger.ok("Modelo descargado")

    Cada línea del log tiene el formato:
        [2024-01-15 09:41:32.145] [SESSION:a3f9] [FASE1] [STEP:pull_model #003] INFO  → Iniciando pull...
    """

    def __init__(
        self,
        name: str,
        log_dir: str = "/logs",
        log_file: Optional[str] = None,
        min_level: int = LEVEL_DEBUG,
        redis_url: Optional[str] = None,
        max_bytes: int = 10 * 1024 * 1024,   # 10 MB por archivo
        backup_count: int = 5,               # mantener 5 archivos rotados
    ):
        self.name        = name
        self.session_id  = uuid.uuid4().hex[:8].upper()
        self.min_level   = min_level
        self._lock       = threading.Lock()
        self._step_count = 0
        self._current_phase = "INIT"
        self._current_step  = None
        self._phase_start_ts: float = time.monotonic()
        self._session_start  = datetime.now()

        # Redis (opcional — no falla si no está disponible)
        # v59.5-AUDIT: HALLAZGO IMPORTANTE — self._redis_set() se llama en
        # CADA línea de log de nivel INFO o superior, en TODA la aplicación
        # (cada L.info/L.ok/L.warn/L.error). Antes usaba socket_timeout=2s —
        # si Redis tenía la más mínima demora, CADA línea de log bloqueaba
        # hasta 2 segundos completos, y una sola operación (como analizar un
        # libro) genera decenas de líneas de log. Esto probablemente pesó
        # tanto o más que los otros bloqueos ya corregidos en esta ronda.
        #
        # No se puede convertir el logger a async sin tocar cientos de call
        # sites (`L.info(...)` se llama en todo el código, sync y async por
        # igual) — el fix correcto acá es un timeout MUY corto específico
        # para esta escritura de "última línea para el visor en vivo", que
        # es puramente informativa (perder una actualización ocasional no
        # importa, bloquear la request sí).
        self._redis = None
        if redis_url:
            try:
                import redis as redis_lib
                self._redis = redis_lib.from_url(
                    redis_url, decode_responses=True,
                    socket_connect_timeout=0.3, socket_timeout=0.3,
                )
                self._redis.ping()
            except Exception:
                self._redis = None  # Redis no disponible — continuar sin él

        # ── Archivo de log ────────────────────────────────────────────
        log_path = Path(log_dir)
        try:
            log_path.mkdir(parents=True, exist_ok=True)
        except Exception:
            # Si /logs no es escribible, usar /tmp como fallback
            log_path = Path("/tmp/bookmerch_logs")
            log_path.mkdir(parents=True, exist_ok=True)

        fname = log_file or f"bookmerch_{name}.log"
        self._log_file = log_path / fname

        # Handler con rotación por tamaño
        self._file_handler = logging.handlers.RotatingFileHandler(
            str(self._log_file),
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        # También guardar log de solo-errores en archivo separado
        self._err_file = log_path / f"bookmerch_{name}.errors.log"
        self._err_handler = logging.handlers.RotatingFileHandler(
            str(self._err_file),
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )

        self._emit_raw(LEVEL_INFO, "═" * 70)
        self._emit_raw(LEVEL_INFO, f"SESSION {self.session_id} — {name.upper()} — {self._session_start.strftime('%Y-%m-%d %H:%M:%S')}")
        self._emit_raw(LEVEL_INFO, f"Log file: {self._log_file}")
        self._emit_raw(LEVEL_INFO, "═" * 70)

    # ── Gestión de fases y pasos ──────────────────────────────────────────

    def phase(self, title: str) -> "BookMerchLogger":
        """Marca el inicio de una fase. Imprime encabezado visible."""
        elapsed = time.monotonic() - self._phase_start_ts
        if self._current_phase != "INIT":
            self._emit_raw(LEVEL_INFO, f"  ╰─ Fase '{self._current_phase}' completada en {elapsed:.1f}s")
        self._current_phase = title
        self._phase_start_ts = time.monotonic()
        self._current_step = None
        sep = "─" * 68
        self._emit_raw(LEVEL_INFO, "")
        self._emit_raw(LEVEL_INFO, sep)
        self._emit_raw(LEVEL_INFO, f"  FASE: {title}")
        self._emit_raw(LEVEL_INFO, sep)
        self._redis_set("log:phase", title)
        return self

    def step(self, name: str) -> "_StepContext":
        """Context manager para un paso con medición de tiempo automática."""
        return _StepContext(self, name)

    def _begin_step(self, name: str) -> tuple[str, float]:
        """Retorna (step_id, start_ts) — el ts se guarda en el _StepContext, NO en el logger."""
        with self._lock:
            self._step_count += 1
            step_id = f"#{self._step_count:03d}"
            self._current_step = f"{name} {step_id}"
            # No guardar start_ts aquí — cada StepContext guarda el suyo propio
            start_ts = time.monotonic()
        self._emit_raw(LEVEL_INFO, f"  ┌─ [{step_id}] {name}")
        self._redis_set("log:step", f"{name} {step_id}")
        return step_id, start_ts

    def _end_step(self, name: str, step_id: str, start_ts: float, ok: bool, exc: Optional[Exception] = None):
        """start_ts viene del _StepContext — correcto incluso con steps anidados."""
        with self._lock:
            self._current_step = None

        elapsed_ms  = (time.monotonic() - start_ts) * 1000
        elapsed_str = f"{elapsed_ms:.0f}ms" if elapsed_ms < 1000 else f"{elapsed_ms/1000:.2f}s"

        if ok:
            self._emit_raw(LEVEL_OK, f"  └─ [{step_id}] {name} completado en {elapsed_str}")
        else:
            self._emit_raw(LEVEL_ERROR, f"  └─ [{step_id}] {name} FALLÓ en {elapsed_str}")
            if exc:
                self._emit_raw(LEVEL_ERROR, f"     Excepción: {type(exc).__name__}: {exc}")
                tb = traceback.format_exc()
                for line in tb.strip().splitlines():
                    self._emit_raw(LEVEL_ERROR, f"     {line}")

    # ── Métodos de log públicos ───────────────────────────────────────────

    def debug(self, msg: str, **extra):
        self._emit(LEVEL_DEBUG, msg, **extra)

    def info(self, msg: str, **extra):
        self._emit(LEVEL_INFO, msg, **extra)

    def ok(self, msg: str, **extra):
        self._emit(LEVEL_OK, msg, **extra)

    def warn(self, msg: str, **extra):
        self._emit(LEVEL_WARN, msg, **extra)

    def error(self, msg: str, exc: Optional[Exception] = None, **extra):
        self._emit(LEVEL_ERROR, msg, exc=exc, **extra)

    def critical(self, msg: str, exc: Optional[Exception] = None, **extra):
        self._emit(LEVEL_CRITICAL, msg, exc=exc, **extra)

    def exception(self, msg: str):
        """Loguea el traceback actual completo como ERROR."""
        tb = traceback.format_exc()
        self._emit(LEVEL_ERROR, msg)
        for line in tb.strip().splitlines():
            self._emit(LEVEL_ERROR, f"  {line}")

    def header(self, title: str):
        """Banner visible para secciones principales."""
        self._emit_raw(LEVEL_INFO, "")
        self._emit_raw(LEVEL_INFO, "╔" + "═" * 68 + "╗")
        self._emit_raw(LEVEL_INFO, f"║  {title:<66}║")
        self._emit_raw(LEVEL_INFO, "╚" + "═" * 68 + "╝")

    def success(self, msg: str):
        """Banner de éxito."""
        self._emit_raw(LEVEL_OK, "")
        self._emit_raw(LEVEL_OK, "┌" + "─" * 68 + "┐")
        self._emit_raw(LEVEL_OK, f"│  ✓  {msg:<63}│")
        self._emit_raw(LEVEL_OK, "└" + "─" * 68 + "┘")
        self._emit_raw(LEVEL_OK, "")

    def fail(self, msg: str, exc: Optional[Exception] = None) -> None:
        """Loguea error fatal, guarda en Redis y termina el proceso."""
        self._emit_raw(LEVEL_CRITICAL, "")
        self._emit_raw(LEVEL_CRITICAL, "╔" + "═" * 68 + "╗")
        self._emit_raw(LEVEL_CRITICAL, f"║  ✗  FALLO FATAL: {msg:<51}║")
        self._emit_raw(LEVEL_CRITICAL, "╚" + "═" * 68 + "╝")
        if exc:
            tb = traceback.format_exc()
            for line in tb.strip().splitlines():
                self._emit_raw(LEVEL_CRITICAL, f"  {line}")
        self._redis_set("setup:last_error", msg)
        self._redis_set("setup:ready", "0")
        self._flush()
        sys.exit(1)

    def dump_env(self):
        """Loguea variables de entorno relevantes para diagnóstico (sin secrets)."""
        self._emit_raw(LEVEL_DEBUG, "── Variables de entorno ──")
        safe_vars = [
            "OLLAMA_URL", "OLLAMA_LOCAL_URL", "OLLAMA_MODEL", "COMFYUI_URL",
            "FLUX_MODEL", "REDIS_URL", "MODELS_DIR", "LOG_DIR",
            "PYTHONUNBUFFERED", "HOSTNAME",
        ]
        for var in safe_vars:
            val = os.getenv(var, "(no definida)")
            # Ocultar tokens/passwords
            if "TOKEN" in var or "SECRET" in var or "PASS" in var:
                val = "***"
            self._emit_raw(LEVEL_DEBUG, f"  {var}={val}")

    def http_call(self, method: str, url: str, status: Any, elapsed_ms: float, detail: str = ""):
        """Loguea una llamada HTTP con método, URL, status y tiempo."""
        ok    = isinstance(status, int) and status < 400
        icon  = "✓" if ok else "✗"
        level = LEVEL_DEBUG if ok else LEVEL_WARN
        msg = f"{icon} HTTP {method} {url} → {status} ({elapsed_ms:.0f}ms)"
        if detail:
            msg += f" | {detail[:120]}"
        self._emit(level, msg)

    def progress(self, label: str, current: int, total: int, unit: str = "MB"):
        """Loguea progreso de descarga (solo cada 10% para no saturar el log)."""
        if total <= 0:
            return
        pct = current / total * 100
        # Solo loguear en múltiplos de 10%
        if int(pct) % 10 == 0 and abs(pct - round(pct / 10) * 10) < 0.5:
            cur_u = current / 1024 / 1024
            tot_u = total  / 1024 / 1024
            self._emit(LEVEL_DEBUG, f"  ↓ {label}: {pct:.0f}%  {cur_u:.0f}/{tot_u:.0f} {unit}")

    # ── Internos ──────────────────────────────────────────────────────────

    def _emit(self, level: int, msg: str, exc: Optional[Exception] = None, **extra):
        if level < self.min_level:
            return
        self._emit_raw(level, msg)
        if exc:
            tb = traceback.format_exc()
            if tb.strip() != "NoneType: None":
                for line in tb.strip().splitlines():
                    self._emit_raw(level, f"  {line}")
        if extra:
            self._emit_raw(LEVEL_DEBUG, f"  ctx: {json.dumps(extra, default=str)}")

    def _emit_raw(self, level: int, msg: str):
        now  = datetime.now()
        ts   = now.strftime("%Y-%m-%d %H:%M:%S.") + f"{now.microsecond // 1000:03d}"
        lvl  = _LEVEL_NAMES.get(level, "?    ")
        icon = _LEVEL_ICONS.get(level, " ")

        with self._lock:
            phase = self._current_phase
            step  = self._current_step or ""

        # Contexto de paso en la línea
        ctx = f"[{phase[:20]:<20}]"
        if step:
            ctx += f" [{step[:20]:<20}]"

        # Línea completa para el archivo (sin colores)
        file_line = f"[{ts}] [{self.session_id}] {ctx} {lvl} {icon} {msg}\n"

        # Línea para stdout (con colores opcionales)
        if _USE_COLOR:
            color = _COLORS.get(level, "")
            stdout_line = f"{color}[{ts}] [{self.session_id}] {lvl} {icon} {msg}{_RESET}"
        else:
            stdout_line = f"[{ts}] [{self.session_id}] {lvl} {icon} {msg}"

        # Escribir a stdout
        print(stdout_line, flush=True)

        # Escribir al archivo de log
        try:
            self._file_handler.stream  # verificar que está abierto
            self._file_handler.emit(logging.makeLogRecord({"msg": file_line.rstrip(), "levelno": level}))
        except Exception:
            # Si el file handler falla, escribir directo
            try:
                with open(str(self._log_file), "a", encoding="utf-8") as f:
                    f.write(file_line)
            except Exception:
                pass  # stdout ya lo tiene, no perder el proceso

        # Escribir a archivo de errores si aplica
        if level >= LEVEL_ERROR:
            try:
                self._err_handler.emit(logging.makeLogRecord({"msg": file_line.rstrip(), "levelno": level}))
            except Exception:
                pass

        # Actualizar Redis con último log para el monitor del frontend
        if level >= LEVEL_INFO:
            entry = f"[{self.session_id}] {lvl} {icon} {msg}"
            self._redis_set(f"log:{self.name}:last_line", entry)   # clave específica del servicio
            self._redis_set("log:last_line", entry)                 # clave genérica (retrocompatibilidad)
            self._redis_set("log:last_ts",   ts)

    def _redis_set(self, key: str, value: str):
        if self._redis is None:
            return
        try:
            self._redis.set(key, value, ex=3600)  # expiran en 1h
        except Exception:
            pass  # Redis caído — silencioso (no queremos loops de error)

    def _flush(self):
        try:
            self._file_handler.flush()
            self._err_handler.flush()
        except Exception:
            pass

    def log_file_path(self) -> str:
        return str(self._log_file)

    def session_summary(self) -> dict:
        elapsed = time.monotonic() - self._phase_start_ts
        return {
            "session_id":  self.session_id,
            "name":        self.name,
            "started_at":  self._session_start.isoformat(),
            "log_file":    str(self._log_file),
            "step_count":  self._step_count,
            "last_phase":  self._current_phase,
            "elapsed_s":   round(elapsed, 1),
        }


# ── Context manager para pasos ────────────────────────────────────────────

class _StepContext:
    """Context manager que mide tiempo y captura excepciones de un paso.
    Cada instancia guarda su propio start_ts — correcto con steps anidados."""

    def __init__(self, logger: BookMerchLogger, name: str):
        self._logger   = logger
        self._name     = name
        self._step_id  = None
        self._start_ts = 0.0

    def __enter__(self) -> "_StepContext":
        self._step_id, self._start_ts = self._logger._begin_step(self._name)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        ok = exc_type is None
        self._logger._end_step(self._name, self._step_id, self._start_ts, ok=ok, exc=exc_val)
        # No suprimir la excepción — dejar que suba para que fail() la capture
        return False


# ── Factory global ────────────────────────────────────────────────────────

_loggers: dict[str, BookMerchLogger] = {}
_loggers_lock = threading.Lock()


def get_logger(
    name: str = "downloader",
    log_dir: str = "/logs",
    redis_url: Optional[str] = None,
) -> BookMerchLogger:
    """
    Retorna el logger singleton para este nombre.
    Idempotente: múltiples llamadas con el mismo nombre retornan el mismo objeto.
    """
    with _loggers_lock:
        if name not in _loggers:
            _loggers[name] = BookMerchLogger(
                name=name,
                log_dir=log_dir,
                redis_url=redis_url,
            )
        return _loggers[name]
