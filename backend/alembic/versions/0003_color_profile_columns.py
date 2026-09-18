"""v42_color_profile_columns — añade columnas de Color Profile a la tabla designs.

Revision ID: 0003_color_profile_columns
Revises: 0002_tech_pack_columns
Create Date: 2026-05-31 00:00:00.000000

Añade (FIX brecha-1):
  - color_profile_svg_url  TEXT  — URL del SVG de paleta Pantone TPX en storage
  - color_profile_data     JSONB — ink_count, pantone_string, swatches [{hex, pantone_name, …}]
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_color_profile_columns"
down_revision = "0002_tech_pack_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("designs", sa.Column("color_profile_svg_url", sa.Text(),          nullable=True))
    op.add_column("designs", sa.Column("color_profile_data",    postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("designs", "color_profile_data")
    op.drop_column("designs", "color_profile_svg_url")
