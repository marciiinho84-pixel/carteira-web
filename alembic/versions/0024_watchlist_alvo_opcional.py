"""watchlist: preço de entrada opcional

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("watchlist") as t:
        t.alter_column("preco_alvo", existing_type=sa.Float(), nullable=True)


def downgrade():
    # sem alvo não cabe na regra antiga: sai da lista, com um valor que não dispara aviso
    op.execute("UPDATE watchlist SET ativo = 0, preco_alvo = 0 WHERE preco_alvo IS NULL")
    with op.batch_alter_table("watchlist") as t:
        t.alter_column("preco_alvo", existing_type=sa.Float(), nullable=False)
