"""proventos_anunciados — dividendos/JCP com valor por ação, data-com e pagamento

Até aqui a coleta da brapi gravava só data e tipo em eventos_corporativos.
Sem o valor por ação e a data-com não dava para calcular o que a carteira tem
a receber.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: a tabela pode já existir
    if "proventos_anunciados" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "proventos_anunciados",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("ticker", sa.Text, nullable=False),
        sa.Column("tipo", sa.Text, nullable=False),
        sa.Column("valor_bruto", sa.Float, nullable=False),
        sa.Column("aprovado_em", sa.Date, nullable=True),
        sa.Column("data_com", sa.Date, nullable=False),
        sa.Column("data_pagamento", sa.Date, nullable=True),
        sa.Column("fonte", sa.Text, nullable=False),
        sa.Column("visto_em", sa.DateTime, nullable=False),
        sa.Column("evento_id", sa.Integer, nullable=True),
        sa.CheckConstraint("tipo IN ('DIVIDENDO','JCP','RENDIMENTO')", name="ck_proventos_anunciados_tipo"),
    )
    op.create_index("ix_proventos_anunciados_ticker_com", "proventos_anunciados", ["ticker", "data_com"])
    op.create_index("ix_proventos_anunciados_pagamento", "proventos_anunciados", ["data_pagamento"])


def downgrade():
    op.drop_table("proventos_anunciados")
