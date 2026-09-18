"""v48 MADWAYS — compositor columns

Revision ID: 0004_madways_compositor
Revises: 0003_color_profile_columns
Create Date: 2026-06-04

Añade:
  - designs.composed_url        TEXT  — PNG compositor MADWAYS (front)
  - designs.print_asset_url     TEXT  — PNG fondo transparente DTG
  - designs.compositor_meta     JSONB — layers/filters aplicados
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision      = "0004_madways_compositor"
down_revision = "0003_color_profile_columns"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(
        sa.text("SELECT column_name FROM information_schema.columns WHERE table_name='designs'")
    )}
    if "composed_url" not in existing:
        op.add_column("designs", sa.Column("composed_url",    sa.Text(),  nullable=True))
    if "print_asset_url" not in existing:
        op.add_column("designs", sa.Column("print_asset_url", sa.Text(),  nullable=True))
    if "compositor_meta" not in existing:
        op.add_column("designs", sa.Column("compositor_meta", JSONB(),    nullable=True))


def downgrade() -> None:
    op.drop_column("designs", "compositor_meta")
    op.drop_column("designs", "print_asset_url")
    op.drop_column("designs", "composed_url")
