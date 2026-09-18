"""v58.6 users — sistema de autenticación (usuarios, roles) + aislamiento

Revision ID: 0007_users
Revises: 0006_gemini_teacher
Create Date: 2026-07-03

Añade la tabla `users` (email/password_hash/role) y la columna `user_id`
en `books` y `designs` para que cada quien vea solo lo suyo (antes no
existía ningún concepto de usuario — todo era una galería global).

user_id se agrega con server_default='' para que las filas existentes
(creadas antes del sistema de auth) no rompan la migración; quedan como
"huérfanas" y solo son visibles para admins hasta que alguien las reclame
manualmente si hace falta.
"""

from alembic import op
import sqlalchemy as sa

revision      = "0007_users"
down_revision = "0006_gemini_teacher"
branch_labels = None
depends_on    = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.drop_index("ix_designs_user_id", table_name="designs")
    op.drop_index("ix_books_user_id",   table_name="books")
    op.drop_column("designs", "user_id")
    op.drop_column("books",   "user_id")
    op.drop_table("users")
