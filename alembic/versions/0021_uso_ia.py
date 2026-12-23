"""uso_ia — gasto com IA por chamada

O Maestro gravava tokens e custo zerados desde a troca de tela: sem registro
não há como aplicar o teto mensal.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: a tabela pode já existir
    if "uso_ia" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "uso_ia",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("criado_em", sa.DateTime, nullable=False),
        sa.Column("origem", sa.Text, nullable=False),
        sa.Column("modelo", sa.Text, nullable=False),
        sa.Column("tokens_entrada", sa.Integer, nullable=False),
        sa.Column("tokens_saida", sa.Integer, nullable=False),
        sa.Column("custo_usd", sa.Float, nullable=False),
        sa.Column("custo_brl", sa.Float, nullable=False),
    )
    op.create_index("ix_uso_ia_criado_em", "uso_ia", ["criado_em"])


def downgrade():
    op.drop_table("uso_ia")
