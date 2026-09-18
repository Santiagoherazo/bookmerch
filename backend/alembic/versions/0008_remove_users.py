"""remove_users — se elimina el sistema de cuentas por completo

Revision ID: 0008_remove_users
Revises: 0007_users
Create Date: 2026-08-04

La app pasa a ser de acceso libre, sin cuentas ni login. Esta migración
deshace exactamente lo que agregó 0007_users: dropea la tabla `users` y
las columnas `user_id` (con sus índices) en `books` y `designs`.

Es una migración "forward" normal (no un downgrade manual) para que
funcione igual en una base de datos que ya tenía 0007_users aplicada
como en una que arranca de cero y corre toda la cadena de punta a punta.
"""

from alembic import op
import sqlalchemy as sa

revision      = "0008_remove_users"
down_revision = "0007_users"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.drop_index("ix_designs_user_id", table_name="designs")
    op.drop_index("ix_books_user_id",   table_name="books")
    op.drop_column("designs", "user_id")
    op.drop_column("books",   "user_id")
    op.drop_table("users")


def downgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id",            sa.String(64),  primary_key=True),
        sa.Column("email",         sa.String(255), nullable=False, unique=True, index=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role",          sa.String(16),  nullable=False, server_default="user"),
        sa.Column("is_active",     sa.Boolean(),   nullable=False, server_default=sa.true()),
        sa.Column("created_at",    sa.Float(),     nullable=False,
                  server_default=sa.text("extract(epoch from now())")),
    )
    op.add_column("books",   sa.Column("user_id", sa.String(64), nullable=False, server_default=""))
    op.add_column("designs", sa.Column("user_id", sa.String(64), nullable=False, server_default=""))
    op.create_index("ix_books_user_id",   "books",   ["user_id"])
    op.create_index("ix_designs_user_id", "designs", ["user_id"])
