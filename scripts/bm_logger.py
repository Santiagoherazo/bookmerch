#!/usr/bin/env python3
"""
bm_logger — Logger autónomo para el contenedor scripts/.

Copia standalone de BookMerchLogger: no depende de backend/ ni de ningún
path externo. El contenedor scripts/ solo recibe bm_logger.py y
download_models.py, así que este módulo debe ser self-contained.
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


# ── Niveles ───────────────────────────────────────────────────────────────

LEVEL_DEBUG    = 10
LEVEL_INFO     = 20
LEVEL_OK       = 25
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

_USE_COLOR = sys.stdout.isatty() and sys.platform != "win32"
_COLORS = {
    LEVEL_DEBUG:    "\033[90m",
    LEVEL_INFO:     "\033[0m",
    LEVEL_OK:       "\033[32m",
    LEVEL_WARN:     "\033[33m",
    LEVEL_ERROR:    "\033[31m",
    LEVEL_CRITICAL: "\033[1;31m",
}
_RESET = "\033[0m"


# ── Clase principal ───────────────────────────────────────────────────────

class BookMerchLogger:
    def __init__(
        self,
        name: str,
        log_dir: str = "/logs",
        log_file: Optional[str] = None,
        min_level: int = LEVEL_DEBUG,
        redis_url: Optional[str] = None,
        max_bytes: int = 10 * 1024 * 1024,
        backup_count: int = 5,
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

        self._redis = None
        if redis_url:
            try:
                import redis as redis_lib
                self._redis = redis_lib.from_url(redis_url, decode_responses=True, socket_timeout=2)
                self._redis.ping()
            except Exception:
                self._redis = None

        log_path = Path(log_dir)
        try:
            log_path.mkdir(parents=True, exist_ok=True)
        except Exception:
            log_path = Path("/tmp/bookmerch_logs")
            log_path.mkdir(parents=True, exist_ok=True)

        fname = log_file or f"bookmerch_{name}.log"
        self._log_file = log_path / fname

        self._file_handler = logging.handlers.RotatingFileHandler(
            str(self._log_file), maxBytes=max_bytes,
            backupCount=backup_count, encoding="utf-8",
        )
        self._err_file = log_path / f"bookmerch_{name}.errors.log"
        self._err_handler = logging.handlers.RotatingFileHandler(
            str(self._err_file), maxBytes=2 * 1024 * 1024,
            backupCount=3, encoding="utf-8",
        )

        self._emit_raw(LEVEL_INFO, "═" * 70)
        self._emit_raw(LEVEL_INFO, f"SESSION {self.session_id} — {name.upper()} — {self._session_start.strftime('%Y-%m-%d %H:%M:%S')}")
        self._emit_raw(LEVEL_INFO, f"Log file: {self._log_file}")
        self._emit_raw(LEVEL_INFO, "═" * 70)

    def phase(self, title: str) -> "BookMerchLogger":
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
        return _StepContext(self, name)

    def _begin_step(self, name: str) -> tuple[str, float]:
        with self._lock:
            self._step_count += 1
            step_id = f"#{self._step_count:03d}"
            self._current_step = f"{name} {step_id}"
            start_ts = time.monotonic()
        self._emit_raw(LEVEL_INFO, f"  ┌─ [{step_id}] {name}")
        self._redis_set("log:step", f"{name} {step_id}")
        return step_id, start_ts

    def _end_step(self, name: str, step_id: str, start_ts: float, ok: bool, exc: Optional[Exception] = None):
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
                for line in traceback.format_exc().strip().splitlines():
                    self._emit_raw(LEVEL_ERROR, f"     {line}")

    def debug(self, msg: str, **extra):    self._emit(LEVEL_DEBUG, msg, **extra)
    def info(self, msg: str, **extra):     self._emit(LEVEL_INFO,  msg, **extra)
    def ok(self, msg: str, **extra):       self._emit(LEVEL_OK,    msg, **extra)
    def warn(self, msg: str, **extra):     self._emit(LEVEL_WARN,  msg, **extra)
    def error(self, msg: str, exc: Optional[Exception] = None, **extra):
        self._emit(LEVEL_ERROR, msg, exc=exc, **extra)
    def critical(self, msg: str, exc: Optional[Exception] = None, **extra):
        self._emit(LEVEL_CRITICAL, msg, exc=exc, **extra)
    def exception(self, msg: str):
        self._emit(LEVEL_ERROR, msg)
        for line in traceback.format_exc().strip().splitlines():
            self._emit(LEVEL_ERROR, f"  {line}")

    def header(self, title: str):
        self._emit_raw(LEVEL_INFO, "")
        self._emit_raw(LEVEL_INFO, "╔" + "═" * 68 + "╗")
        self._emit_raw(LEVEL_INFO, f"║  {title:<66}║")
        self._emit_raw(LEVEL_INFO, "╚" + "═" * 68 + "╝")

    def success(self, msg: str):
        self._emit_raw(LEVEL_OK, "")
        self._emit_raw(LEVEL_OK, "┌" + "─" * 68 + "┐")
        self._emit_raw(LEVEL_OK, f"│  ✓  {msg:<63}│")
        self._emit_raw(LEVEL_OK, "└" + "─" * 68 + "┘")
        self._emit_raw(LEVEL_OK, "")

    def fail(self, msg: str, exc: Optional[Exception] = None) -> None:
        self._emit_raw(LEVEL_CRITICAL, "")
        self._emit_raw(LEVEL_CRITICAL, "╔" + "═" * 68 + "╗")
        self._emit_raw(LEVEL_CRITICAL, f"║  ✗  FALLO FATAL: {msg:<51}║")
        self._emit_raw(LEVEL_CRITICAL, "╚" + "═" * 68 + "╝")
        if exc:
            for line in traceback.format_exc().strip().splitlines():
                self._emit_raw(LEVEL_CRITICAL, f"  {line}")
        self._redis_set("setup:last_error", msg)
        self._redis_set("setup:ready", "0")
        self._flush()
        sys.exit(1)

    def dump_env(self):
        self._emit_raw(LEVEL_DEBUG, "── Variables de entorno ──")
        safe_vars = [
            "OLLAMA_URL", "OLLAMA_LOCAL_URL", "OLLAMA_MODEL", "COMFYUI_URL",
            "FLUX_MODEL", "REDIS_URL", "MODELS_DIR", "LOG_DIR",
            "PYTHONUNBUFFERED", "HOSTNAME",
        ]
        for var in safe_vars:
            val = os.getenv(var, "(no definida)")
            if any(k in var for k in ("TOKEN", "SECRET", "PASS")):
                val = "***"
            self._emit_raw(LEVEL_DEBUG, f"  {var}={val}")

    def http_call(self, method: str, url: str, status: Any, elapsed_ms: float, detail: str = ""):
        ok    = isinstance(status, int) and status < 400
        level = LEVEL_DEBUG if ok else LEVEL_WARN
        icon  = "✓" if ok else "✗"
        msg = f"{icon} HTTP {method} {url} → {status} ({elapsed_ms:.0f}ms)"
        if detail:
            msg += f" | {detail[:120]}"
        self._emit(level, msg)

    def progress(self, label: str, current: int, total: int, unit: str = "MB"):
        if total <= 0:
            return
        pct = current / total * 100
        if int(pct) % 10 == 0 and abs(pct - round(pct / 10) * 10) < 0.5:
            cur_u = current / 1024 / 1024
            tot_u = total   / 1024 / 1024
            self._emit(LEVEL_DEBUG, f"  ↓ {label}: {pct:.0f}%  {cur_u:.0f}/{tot_u:.0f} {unit}")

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
        ctx = f"[{phase[:20]:<20}]"
        if step:
            ctx += f" [{step[:20]:<20}]"
        file_line = f"[{ts}] [{self.session_id}] {ctx} {lvl} {icon} {msg}\n"
        if _USE_COLOR:
            color = _COLORS.get(level, "")
            stdout_line = f"{color}[{ts}] [{self.session_id}] {lvl} {icon} {msg}{_RESET}"
        else:
            stdout_line = f"[{ts}] [{self.session_id}] {lvl} {icon} {msg}"
        print(stdout_line, flush=True)
        try:
            self._file_handler.emit(logging.makeLogRecord({"msg": file_line.rstrip(), "levelno": level}))
        except Exception:
            try:
                with open(str(self._log_file), "a", encoding="utf-8") as f:
                    f.write(file_line)
            except Exception:
                pass
        if level >= LEVEL_ERROR:
            try:
                self._err_handler.emit(logging.makeLogRecord({"msg": file_line.rstrip(), "levelno": level}))
            except Exception:
                pass
        if level >= LEVEL_INFO:
            entry = f"[{self.session_id}] {lvl} {icon} {msg}"
            self._redis_set(f"log:{self.name}:last_line", entry)
            self._redis_set("log:last_line", entry)
            self._redis_set("log:last_ts",   ts)

    def _redis_set(self, key: str, value: str):
        if self._redis is None:
            return
        try:
            self._redis.set(key, value, ex=3600)
        except Exception:
            pass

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
    def __init__(self, logger: BookMerchLogger, name: str):
        self._logger   = logger
        self._name     = name
        self._step_id  = None
        self._start_ts = 0.0

    def __enter__(self) -> "_StepContext":
        self._step_id, self._start_ts = self._logger._begin_step(self._name)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._logger._end_step(self._name, self._step_id, self._start_ts, ok=exc_type is None, exc=exc_val)
        return False


# ── Alias y factory ───────────────────────────────────────────────────────

# BmLogger es alias de compatibilidad por si algún script lo usa directamente
BmLogger = BookMerchLogger

_loggers: dict[str, BookMerchLogger] = {}
_loggers_lock = threading.Lock()


def get_logger(
    name: str = "downloader",
    log_dir: str = "/logs",
    redis_url: Optional[str] = None,
) -> BookMerchLogger:
    with _loggers_lock:
        if name not in _loggers:
            _loggers[name] = BookMerchLogger(name=name, log_dir=log_dir, redis_url=redis_url)
        return _loggers[name]
