"""v58 gemini_teacher — tabla de few-shot examples

Revision ID: 0006_gemini_teacher
Revises: 0005_web_research
Create Date: 2026-06-17

Añade tabla gemini_examples para persistir los few-shot examples
generados por Gemini Teacher. La tabla está diseñada para crecer
lentamente (máx ~200 filas) — los ejemplos malos se descartan automáticamente.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision    = "0006_gemini_teacher"
down_revision = "0005_web_research"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.create_table(
        "gemini_examples",
        sa.Column("id",            sa.String(32),  primary_key=True),
        sa.Column("category",      sa.String(64),  nullable=False, index=True),
        sa.Column("genero",        sa.String(128), nullable=True,  index=True),
        sa.Column("tipo",          sa.String(128), nullable=True),
        sa.Column("input_context", sa.Text,        nullable=True),
        sa.Column("ollama_output", sa.Text,        nullable=True),
        sa.Column("ideal_output",  sa.Text,        nullable=False),
        sa.Column("score_before",  sa.Float,       nullable=True),
        sa.Column("score_after",   sa.Float,       nullable=True),
        sa.Column("tags",          JSONB,          nullable=True),
        sa.Column("created_at",    sa.Float,       nullable=True),
    )


def downgrade() -> None:
    op.drop_table("gemini_examples")
