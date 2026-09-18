"""v55 web_research — analysis cache enrichment

Revision ID: 0005_web_research
Revises: 0004_madways_compositor
Create Date: 2026-06-09

Añade:
  - analysis_cache.web_research  JSONB nullable
    Almacena el BookResearch (contexto cultural de internet) junto con el
    análisis LLM. Al ser nullable, los registros existentes conservan NULL
    y el código los trata como "sin research" — retrocompatible.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_web_research"
down_revision = "0004_madways_compositor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Columna nullable — los libros ya analizados tendrán NULL hasta que se
    # vuelvan a analizar (la próxima vez que el usuario suba el PDF).
    op.add_column(
        "analysis_cache",
        sa.Column("web_research", JSONB, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("analysis_cache", "web_research")
