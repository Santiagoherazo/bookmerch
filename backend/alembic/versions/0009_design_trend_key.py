"""Suma `trend_key` a la tabla `designs`.

El campo existía en `GpuJob` desde v48 y se guardsaba en la entidad `Design`
en memoria, pero no en la base: la API respondía `trend_key: null` siempre,
así que no había forma de saber con qué tendencia se había generado una
camiseta ya terminada. La tendencia sí llegaba al prompt (arreglo de este
mismo lote), pero sin esta columna el resultado no queda registrado.

Es una columna nueva nullable y sin server_default a propósito: los diseños
ya guardados no inventan una tendencia, quedan en NULL, que es la verdad
sobre cómo se generaron.
"""

from alembic import op
import sqlalchemy as sa

revision      = "0009_design_trend_key"
down_revision = "0008_remove_users"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.add_column("designs", sa.Column("trend_key", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("designs", "trend_key")
