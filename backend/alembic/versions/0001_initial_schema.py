"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-05-30

FIX v38-MED: El directorio alembic/versions/ estaba vacío — sin migraciones
registradas. Esto impide migrar una DB existente ante cambios de schema.
Esta migración inicial refleja el schema actual (books, designs, analysis_cache).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"   # FIX: corregido para que coincida con down_revision de 0002
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "books",
        sa.Column("id",           sa.String(64),   primary_key=True),
        sa.Column("filename",     sa.String(512),  nullable=False),
        sa.Column("path",         sa.String(1024), nullable=False),
        sa.Column("status",       sa.String(32),   nullable=False, server_default="uploaded"),
        sa.Column("progress",     sa.Integer(),    nullable=False, server_default="0"),
        sa.Column("error",        sa.Text(),       nullable=True),
        sa.Column("client_brief", sa.Text(),       nullable=True),
        sa.Column("analysis",     postgresql.JSONB(), nullable=True),
        sa.Column("ideas",        postgresql.JSONB(), nullable=True),
        sa.Column("content_hash", sa.String(64),   nullable=True, index=True),
        # BUG-NUEVO-C FIX: created_at faltaba en la migración 0001 pero sí está en el ORM BookRow.
        # Sin esta columna, find_all_async (ORDER BY books.created_at.desc()) lanza
        # ProgrammingError: column "created_at" does not exist en una DB fresca.
        sa.Column("created_at",   sa.Float(),      nullable=False, server_default=sa.text("extract(epoch from now())")),
    )

    op.create_table(
        "designs",
        sa.Column("id",               sa.String(64),  primary_key=True),
        sa.Column("book_id",          sa.String(64),  nullable=False, index=True),
        sa.ForeignKeyConstraint(["book_id"], ["books.id"], name="fk_designs_book_id", ondelete="CASCADE"),
        sa.Column("idea_index",       sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("garment",          sa.String(32),  nullable=False, server_default="tshirt"),
        sa.Column("style",            sa.String(32),  nullable=False, server_default="lineart"),
        sa.Column("status",           sa.String(32),  nullable=False, server_default="queued"),
        sa.Column("progress",         sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("prompt_used",      sa.Text(),      nullable=False, server_default=""),
        sa.Column("image_url",        sa.Text(),      nullable=True),
        sa.Column("image_url_back",   sa.Text(),      nullable=True),
        sa.Column("error",            sa.Text(),      nullable=True),
        sa.Column("idea",             postgresql.JSONB(), nullable=True),
        sa.Column("learned_style_id", sa.String(64),  nullable=True),
        sa.Column("created_at",       sa.Float(),     nullable=False, server_default=sa.text("extract(epoch from now())")),
    )

    op.create_table(
        "analysis_cache",
        sa.Column("content_hash", sa.String(64),       primary_key=True),
        sa.Column("analysis",     postgresql.JSONB(),   nullable=False),
        sa.Column("ideas",        postgresql.JSONB(),   nullable=False),
        sa.Column("created_at",   sa.Float(),           nullable=False, server_default=sa.text("extract(epoch from now())")),
    )


def downgrade() -> None:
    op.drop_table("analysis_cache")
    op.drop_table("designs")
    op.drop_table("books")
