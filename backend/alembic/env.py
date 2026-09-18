"""Alembic env.py — async migrations para BookMerch."""
import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine
from alembic import context

# v62 (auditoría, Fase 4): sin esto `alembic upgrade head` lanzaba
# ModuleNotFoundError: No module named 'infrastructure' — env.py se ejecuta
# desde el entrypoint de alembic (/usr/local/bin) y /app no estaba en sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from infrastructure.postgres import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _async_url() -> str:
    url = os.getenv("POSTGRES_URL", "") or config.get_main_option("sqlalchemy.url") or ""
    if "+asyncpg" in url:
        return url
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


def _sync_url() -> str:
    """URL sin driver async, para modo offline de Alembic (solo necesita el dialecto)."""
    url = os.getenv("POSTGRES_URL", "") or config.get_main_option("sqlalchemy.url") or ""
    # FIX v38-MED: modo offline no usa el driver real, solo el dialecto.
    # Usar asyncpg en offline genera warnings innecesarios. Forzamos URL sync.
    url = url.replace("postgresql+asyncpg://", "postgresql://")
    url = url.replace("postgres://", "postgresql://")
    return url


def run_migrations_offline():
    # FIX v38-MED: usar URL síncrona en modo offline
    url = _sync_url()
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online():
    connectable = create_async_engine(_async_url())
    async with connectable.connect() as connection:
        await connection.run_sync(
            # v62 (auditoría, Fase 4): el parámetro correcto de alembic es
            # `connection`, no `conn` — con `conn` la conexión se perdía en **kw
            # y alembic lanzaba "Connection, url, or dialect_name is required".
            lambda conn: context.configure(connection=conn, target_metadata=target_metadata)
        )
        async with connection.begin():
            await connection.run_sync(lambda conn: context.run_migrations())
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    # MED-6 FIX: asyncio.run() falla con RuntimeError si ya hay un event loop activo
    # (ej: scripts de CI o pytest-asyncio). Usar get_event_loop con fallback robusto.
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Loop activo (pytest-asyncio, Jupyter, etc.) — crear un loop nuevo temporal
            import concurrent.futures as _cf
            with _cf.ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(asyncio.run, run_migrations_online()).result()
        else:
            loop.run_until_complete(run_migrations_online())
    except RuntimeError:
        asyncio.run(run_migrations_online())
