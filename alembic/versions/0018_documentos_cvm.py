"""documentos_cvm + empresas_cvm; novas categorias do feed

`documentos_cvm` guarda os documentos entregues à CVM pelas empresas dos
ativos acompanhados (carteira + watchlist), com data E HORA de entrega e link.
`empresas_cvm` é o mapa oficial ticker → CNPJ/código CVM (Formulário Cadastral).
`observacoes_feed` passa a aceitar DOCUMENTO, RSI e ALVO.

Só acrescenta: nenhuma tabela ou linha existente é alterada. O backend roda
`create_all` ao subir, então as tabelas podem já existir quando a migração
roda — nesse caso, só o que falta é aplicado.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_CK = "ck_observacoes_feed_categoria"
_ANTES = "categoria IN ('ALERTA','TESE','IPS','TECNICO','FUNDAMENTALISTA','NOTICIA','MACRO')"
_DEPOIS = (
    "categoria IN ('ALERTA','TESE','IPS','TECNICO','FUNDAMENTALISTA','NOTICIA','MACRO',"
    "'DOCUMENTO','RSI','ALVO')"
)


def upgrade():
    existentes = set(sa.inspect(op.get_bind()).get_table_names())

    if "empresas_cvm" not in existentes:
        op.create_table(
            "empresas_cvm",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("ticker", sa.Text, nullable=False),
            sa.Column("cnpj", sa.Text, nullable=False),
            sa.Column("codigo_cvm", sa.Text, nullable=False),
            sa.Column("nome", sa.Text, nullable=True),
            sa.Column("atualizado_em", sa.DateTime, nullable=False),
            sa.UniqueConstraint("ticker", name="uq_empresas_cvm_ticker"),
        )
        op.create_index("ix_empresas_cvm_codigo", "empresas_cvm", ["codigo_cvm"])

    if "documentos_cvm" not in existentes:
        op.create_table(
            "documentos_cvm",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("ticker", sa.Text, nullable=False),
            sa.Column("protocolo", sa.Text, nullable=False),
            sa.Column("versao", sa.Integer, nullable=False),
            sa.Column("categoria", sa.Text, nullable=False),
            sa.Column("tipo", sa.Text, nullable=True),
            sa.Column("especie", sa.Text, nullable=True),
            sa.Column("assunto", sa.Text, nullable=True),
            sa.Column("referencia", sa.Text, nullable=True),
            sa.Column("entregue_em", sa.DateTime, nullable=False),
            sa.Column("url", sa.Text, nullable=False),
            sa.Column("fonte", sa.Text, nullable=False),
            sa.Column("coletado_em", sa.DateTime, nullable=False),
            sa.UniqueConstraint("ticker", "protocolo", "versao", name="uq_documentos_cvm_doc"),
            sa.CheckConstraint("fonte IN ('rad','ipe')", name="ck_documentos_cvm_fonte"),
        )
        op.create_index("ix_documentos_cvm_ticker_entrega", "documentos_cvm", ["ticker", "entregue_em"])

    with op.batch_alter_table("observacoes_feed") as b:
        b.drop_constraint(_CK, type_="check")
        b.create_check_constraint(_CK, _DEPOIS)


def downgrade():
    op.execute("DELETE FROM observacoes_feed WHERE categoria IN ('DOCUMENTO','RSI','ALVO')")
    with op.batch_alter_table("observacoes_feed") as b:
        b.drop_constraint(_CK, type_="check")
        b.create_check_constraint(_CK, _ANTES)
    op.drop_index("ix_documentos_cvm_ticker_entrega", table_name="documentos_cvm")
    op.drop_table("documentos_cvm")
    op.drop_index("ix_empresas_cvm_codigo", table_name="empresas_cvm")
    op.drop_table("empresas_cvm")
