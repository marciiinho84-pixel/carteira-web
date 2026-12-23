"""investigacoes e tese_perguntas — o Vigia e o Crítico leem, o app confere

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: as tabelas podem já existir
    existentes = sa.inspect(op.get_bind()).get_table_names()
    if "investigacoes" not in existentes:
        op.create_table(
            "investigacoes",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("tese_id", sa.Integer, sa.ForeignKey("teses.id", ondelete="CASCADE"), nullable=False),
            sa.Column("chave", sa.Text, nullable=False),
            sa.Column("titulo", sa.Text, nullable=False),
            sa.Column("url", sa.Text, nullable=True),
            sa.Column("resultado", sa.Text, nullable=False),
            sa.Column("resumo", sa.Text, nullable=False, server_default=""),
            sa.Column("detalhe_json", sa.Text, nullable=True),
            sa.Column("tentativas", sa.Integer, nullable=False, server_default="1"),
            sa.Column("criado_em", sa.DateTime, nullable=False),
            sa.UniqueConstraint("tese_id", "chave", name="uq_investigacoes_tese_chave"),
            sa.CheckConstraint(
                "resultado IN ('SEM_EFEITO','REFORCA','DUVIDA','CHAMADA','SEM_TEXTO','ERRO')",
                name="ck_investigacoes_resultado"),
        )
    if "tese_perguntas" not in existentes:
        op.create_table(
            "tese_perguntas",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("tese_id", sa.Integer, sa.ForeignKey("teses.id", ondelete="CASCADE"), nullable=False),
            sa.Column("investigacao_id", sa.Integer, sa.ForeignKey("investigacoes.id", ondelete="SET NULL"), nullable=True),
            sa.Column("pergunta", sa.Text, nullable=False),
            sa.Column("estado", sa.Text, nullable=False, server_default="ABERTA"),
            sa.Column("resposta", sa.Text, nullable=True),
            sa.Column("criado_em", sa.DateTime, nullable=False),
            sa.Column("fechada_em", sa.DateTime, nullable=True),
            sa.CheckConstraint("estado IN ('ABERTA','RESPONDIDA','DISPENSADA')", name="ck_tese_perguntas_estado"),
        )
        op.create_index("ix_tese_perguntas_tese", "tese_perguntas", ["tese_id"])


def downgrade():
    op.drop_table("tese_perguntas")
    op.drop_table("investigacoes")
