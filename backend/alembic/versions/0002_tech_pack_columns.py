"""v42_tech_pack_columns — añade columnas del Tech Pack a la tabla designs.

Revision ID: 0002_tech_pack_columns
Revises: 0001_initial_schema
Create Date: 2025-01-01 00:00:00.000000

Añade:
  - narrative       JSONB — NarrativeCopy (headline, tagline, body_copy, hashtags, …)
  - print_svg_url   TEXT  — URL del Print SVG en storage
  - print_svg_layers JSONB — lista de InkLayer (pantone_code, hex, label, coverage_pct, …)
  - print_svg_paths INTEGER — total de paths vectoriales del SVG
  - print_svg_mm_w  FLOAT — ancho del canvas en mm
  - print_svg_mm_h  FLOAT — alto del canvas en mm
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers
revision = "0002_tech_pack_columns"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("designs", sa.Column("narrative",        postgresql.JSONB(), nullable=True))
    op.add_column("designs", sa.Column("print_svg_url",    sa.Text(),          nullable=True))
    op.add_column("designs", sa.Column("print_svg_layers", postgresql.JSONB(), nullable=True))
    op.add_column("designs", sa.Column("print_svg_paths",  sa.Integer(),       nullable=True))
    op.add_column("designs", sa.Column("print_svg_mm_w",   sa.Float(),         nullable=True))
    op.add_column("designs", sa.Column("print_svg_mm_h",   sa.Float(),         nullable=True))


def downgrade() -> None:
    op.drop_column("designs", "print_svg_mm_h")
    op.drop_column("designs", "print_svg_mm_w")
    op.drop_column("designs", "print_svg_paths")
    op.drop_column("designs", "print_svg_layers")
    op.drop_column("designs", "print_svg_url")
    op.drop_column("designs", "narrative")
