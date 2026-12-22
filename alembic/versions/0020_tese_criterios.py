"""tese_criterios + indicadores_cvm — critérios de tese medidos pelo app

Até aqui o critério de invalidação era só texto livre: ninguém o comparava com
nada. `tese_criterios` guarda medida, limite e situação; `indicadores_cvm`, o
histórico trimestral calculado dos balanços oficiais.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: as tabelas podem já existir
    existentes = set(sa.inspect(op.get_bind()).get_table_names())
    if "indicadores_cvm" not in existentes:
        op.create_table(
            "indicadores_cvm",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("ticker", sa.Text, nullable=False),
            sa.Column("periodo", sa.Date, nullable=False),
            sa.Column("indicador", sa.Text, nullable=False),
            sa.Column("valor", sa.Float, nullable=True),
            sa.Column("nota", sa.Text, nullable=True),
            sa.Column("calculado_em", sa.DateTime, nullable=False),
            sa.UniqueConstraint("ticker", "periodo", "indicador", name="uq_indicadores_cvm"),
        )
    if "tese_criterios" not in existentes:
        op.create_table(
            "tese_criterios",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("tese_id", sa.Integer, sa.ForeignKey("teses.id", ondelete="CASCADE"), nullable=False),
            sa.Column("descricao", sa.Text, nullable=False),
            sa.Column("indicador", sa.Text, nullable=True),
            sa.Column("regra", sa.Text, nullable=True),
            sa.Column("limite", sa.Float, nullable=True),
            sa.Column("periodos", sa.Integer, nullable=False, server_default="1"),
            sa.Column("justificativa", sa.Text, nullable=True),
            sa.Column("estado", sa.Text, nullable=False, server_default="PROPOSTO"),
            sa.Column("origem", sa.Text, nullable=False, server_default="maestro"),
            sa.Column("situacao", sa.Text, nullable=False, server_default="SEM_DADO"),
            sa.Column("valor_atual", sa.Float, nullable=True),
            sa.Column("periodo_atual", sa.Date, nullable=True),
            sa.Column("nota", sa.Text, nullable=True),
            sa.Column("criado_em", sa.DateTime, nullable=False),
            sa.Column("avaliado_em", sa.DateTime, nullable=True),
            sa.CheckConstraint("estado IN ('PROPOSTO','ATIVO','RECUSADO')", name="ck_tese_criterios_estado"),
            sa.CheckConstraint("origem IN ('maestro','usuario')", name="ck_tese_criterios_origem"),
            sa.CheckConstraint("regra IS NULL OR regra IN ('MAX','MIN','NAO_SUBIR','NAO_CAIR')", name="ck_tese_criterios_regra"),
            sa.CheckConstraint("situacao IN ('OK','ATENCAO','ACIONADO','SEM_DADO','MANUAL')", name="ck_tese_criterios_situacao"),
        )
        op.create_index("ix_tese_criterios_tese", "tese_criterios", ["tese_id"])


def downgrade():
    op.drop_table("tese_criterios")
    op.drop_table("indicadores_cvm")
