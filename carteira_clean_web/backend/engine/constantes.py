"""Constantes compartilhadas por todos os módulos do engine."""

from datetime import date

DATA_INICIO = date(2026, 1, 2)
DATA_CAIXA_TRANSICAO = date(2026, 5, 17)

COTIZADO_PUBLICO = {"Ação BR", "BDR", "BDR de ETF", "ETF BR"}
COTIZADO_PRIVADO = {"Fundo CP", "Fundo de Pensão", "Fundo Indexado", "Tesouro Direto"}
AGREGADO_PRIVADO = {"Letra de Crédito"}

# Preço manual vale por até LOOKBACK_PRECO_MANUAL dias; depois disso a posição
# cai para o custo. Fundo de pensão é exceção: a FUNCEF publica a cota do mês M
# só no início de M+2, então a última cota conhecida vale sem limite (e um
# alerta avisa quando passa de DIAS_AVISO_COTA_DEFASADA).
LOOKBACK_PRECO_MANUAL = 60
FAMILIAS_COTA_SEM_LIMITE = {"Fundo de Pensão"}
DIAS_AVISO_COTA_DEFASADA = 60

FLUXOS_EXTERNOS = {"APORTE_EXTERNO", "RESGATE_EXTERNO", "CONTRIBUICAO"}
COMPRAS = {"COMPRA", "SALDO_INICIAL", "BONIFICACAO", "APORTE"}
VENDAS = {"VENDA", "VENCIMENTO", "RESGATE"}
PROVENTOS = {"DIVIDENDO", "JCP", "RENDIMENTO", "AMORTIZACAO"}
