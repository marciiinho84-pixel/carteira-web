"""
engine/indicadores_cvm.py — Indicadores calculados dos balanços oficiais (CVM).

Lê ITR (trimestral) e DFP (anual) dos Dados Abertos e calcula, por trimestre,
os números que servem de critério de tese. Tudo consolidado e acumulado em 12
meses, para o trimestre fraco ou sazonal não disparar um critério sozinho:

  12 meses = acumulado do ano + ano anterior inteiro − mesmo acumulado do ano anterior

Diferenças esperadas em relação ao release da empresa: aqui a dívida líquida
não inclui arrendamento e o EBITDA é o contábil, sem os ajustes da companhia.
O Yahoo costuma dar outro número (inclui arrendamento na dívida).

Bancos e seguradoras usam outro plano de contas: dívida e EBITDA não se aplicam
e ficam vazios — nunca são estimados.
"""
from __future__ import annotations

import csv
import io
import re
import tempfile
import zipfile
from datetime import date, timedelta

import requests

from .ingestao_utils import get_logger, retry_padrao

log = get_logger("indicadores_cvm")

_URL = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/{doc}/DADOS/{doc_min}_cia_aberta_{ano}.zip"
_HEADERS = {"User-Agent": "monitor-documentos-cvm/1.0 (uso pessoal)"}
_TIMEOUT = 120

# conta → (campo, trecho que a descrição precisa conter). A descrição é conferida
# porque o mesmo código significa outra coisa no plano de contas dos bancos.
_CONTAS = {
    "DRE": {
        "3.01": ("receita", "Venda de Bens"),
        "3.05": ("ebit", "Antes do Resultado Financeiro"),
        "3.11": ("lucro", "Consolidado do Período"),
    },
    "DFC": {"6.01": ("caixa_op", "Atividades Operacionais")},
    "BPA": {"1.01.01": ("caixa", "Caixa e Equivalentes"), "1.01.02": ("aplicacoes", "Aplicações Financeiras")},
    "BPP": {"2.01.04": ("divida_cp", "Empréstimos e Financiamentos"), "2.02.01": ("divida_lp", "Empréstimos e Financiamentos")},
}
# Há empresa que registra a dívida em "Outros" em vez das contas padrão (ALOS3:
# "Empréstimos, financiamentos e debêntures" em 2.01.05.02.05). Arrendamento e
# empréstimo compulsório (Eletrobras) não são dívida financeira.
_RE_DIVIDA_FORA = re.compile(r"empr[eé]stimo|financiamento|deb[eê]nture", re.I)
_RE_NAO_DIVIDA = re.compile(r"arrendamento|compuls[oó]rio", re.I)
_RE_OUTROS = re.compile(r"2\.0[12]\.0[25]\.02\.\d+")
# Quem tem seguradora guarda em "aplicações" o dinheiro dos segurados (RDOR3 +
# SulAmérica): descontá-lo da dívida faria a empresa parecer quase sem dívida.
_RE_SEGUROS = re.compile(r"contratos? de (res)?seguro|t[eé]cnicas de seguro", re.I)
_TABELAS = {"DRE_con": "DRE", "DFC_MI_con": "DFC", "DFC_MD_con": "DFC", "BPA_con": "BPA", "BPP_con": "BPP"}


# campos formados por mais de uma linha do balanço
_SOMAM = ("da", "divida_outros", "seguros")


@retry_padrao
def _baixar(doc: str, ano: int):
    """Baixa para arquivo temporário (30 MB): a VM não tem memória para segurar."""
    arq = tempfile.TemporaryFile()
    with requests.get(_URL.format(doc=doc, doc_min=doc.lower(), ano=ano), headers=_HEADERS, timeout=_TIMEOUT, stream=True) as r:
        r.raise_for_status()
        for pedaco in r.iter_content(1 << 20):
            arq.write(pedaco)
    arq.seek(0)
    return arq


def ler_demonstracoes(arquivo, codigos: set[str]) -> dict[str, dict]:
    """{codigo: {(fim, inicio): {campo: valor em R$}}} das empresas pedidas.

    Fluxos (DRE, DFC) têm início; saldos (BPA, BPP) têm início None. Vale a
    última versão entregue de cada documento.
    """
    out: dict[str, dict] = {c: {} for c in codigos}
    versoes: dict[tuple, int] = {}
    with zipfile.ZipFile(arquivo) as zf:
        for nome in zf.namelist():
            tabela = next((t for s, t in _TABELAS.items() if f"_{s}_" in nome), None)
            if tabela is None:
                continue
            with zf.open(nome) as f:
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";"):
                    codigo = r["CD_CVM"].lstrip("0")
                    if codigo not in codigos:
                        continue
                    conta, desc = r["CD_CONTA"], r["DS_CONTA"]
                    campo, trecho = _CONTAS[tabela].get(conta, (None, None))
                    if campo is None and tabela == "DFC" and conta.startswith("6.01.") and "eprecia" in desc:
                        campo, trecho = "da", ""  # depreciação e amortização: linha livre dentro de 6.01
                    if campo is None and tabela == "BPP":
                        if _RE_SEGUROS.search(desc):
                            campo, trecho = "seguros", ""
                        elif _RE_OUTROS.fullmatch(conta) and _RE_DIVIDA_FORA.search(desc) and not _RE_NAO_DIVIDA.search(desc):
                            campo, trecho = "divida_outros", ""
                    if campo is None or trecho not in desc:
                        continue
                    ultimo = r["ORDEM_EXERC"].startswith("Ú")
                    if not ultimo and tabela in ("BPA", "BPP"):
                        continue
                    versao = int(r["VERSAO"])
                    escala = 1000 if r["ESCALA_MOEDA"].strip().upper() == "MIL" else 1
                    chave = (r["DT_FIM_EXERC"], r.get("DT_INI_EXERC") or None)
                    # a coluna do ano anterior (PENÚLTIMO) só vale se o documento
                    # próprio daquele período não estiver neste arquivo
                    marca = (codigo, chave, campo, conta)
                    ordem = versao + (1000 if ultimo else 0)
                    if versoes.get(marca, -1) > ordem:
                        continue
                    versoes[marca] = ordem
                    linha = out[codigo].setdefault(chave, {})
                    valor = float(r["VL_CONTA"]) * escala
                    if campo in _SOMAM:
                        linha.setdefault(f"_{campo}", {})[conta] = valor
                    else:
                        linha[campo] = valor
    for periodos in out.values():
        for linha in periodos.values():
            for campo in _SOMAM:
                if f"_{campo}" in linha:
                    linha[campo] = sum(linha.pop(f"_{campo}").values())
    return out


def _doze_meses(fluxos: dict, fim: date, campo: str) -> float | None:
    """Soma móvel de 12 meses terminando em `fim`; None se faltar qualquer parte."""
    def pega(inicio: date, ate: date):
        return fluxos.get((str(ate), str(inicio)), {}).get(campo)

    inicio_ano = date(fim.year, 1, 1)
    acumulado = pega(inicio_ano, fim)
    if fim.month == 12:
        return acumulado
    anterior = pega(date(fim.year - 1, 1, 1), date(fim.year - 1, 12, 31))
    mesmo_periodo = pega(date(fim.year - 1, 1, 1), _mesmo_dia_ano_anterior(fim))
    if None in (acumulado, anterior, mesmo_periodo):
        return None
    return acumulado + anterior - mesmo_periodo


def _mesmo_dia_ano_anterior(d: date) -> date:
    # fim de mês → fim do mesmo mês (fevereiro bissexto)
    prox = date(d.year - 1 + d.month // 12, d.month % 12 + 1, 1)
    return prox - timedelta(days=1)


def _div(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b is not None and b > 0 else None


def calcular_indicadores(demonstracoes: dict) -> list[dict]:
    """Um registro por trimestre, do mais antigo ao mais recente."""
    out = []
    fins = sorted({date.fromisoformat(f) for f, ini in demonstracoes if ini is None})
    for fim in fins:
        saldo = demonstracoes.get((str(fim), None), {})
        v = {c: _doze_meses(demonstracoes, fim, c) for c in ("receita", "ebit", "lucro", "caixa_op", "da")}
        ebitda = v["ebit"] + abs(v["da"]) if None not in (v["ebit"], v["da"]) else None
        divida = bruta = None
        if "divida_cp" in saldo and "divida_lp" in saldo and "caixa" in saldo:
            bruta = saldo["divida_cp"] + saldo["divida_lp"] + saldo.get("divida_outros", 0.0)
            divida = bruta - saldo["caixa"] - saldo.get("aplicacoes", 0.0)
        tem_seguros = saldo.get("seguros", 0.0) > 0
        if tem_seguros:
            divida = None
        ind = {
            "DIV_LIQ_EBITDA": _div(divida, ebitda),
            "DIV_BRUTA_EBITDA": _div(bruta, ebitda),
            "MARGEM_EBITDA": _pct(_div(ebitda, v["receita"])),
            "MARGEM_LIQUIDA": _pct(_div(v["lucro"], v["receita"])),
            "CAIXA_SOBRE_LUCRO": _pct(_div(v["caixa_op"], v["lucro"])),
        }
        out.append({
            "periodo": fim,
            "receita_12m": v["receita"], "ebitda_12m": ebitda, "lucro_12m": v["lucro"],
            "caixa_operacional_12m": v["caixa_op"], "divida_liquida": divida,
            **ind,
            "notas": {
                # Aura: entrega o balanço sem abrir a depreciação; sem ela não há EBITDA
                k: "a empresa não informa a depreciação em separado: o EBITDA não pode ser calculado"
                if "EBITDA" in k and v["ebit"] is not None and v["da"] is None
                else _motivo(k, "divida_cp" not in saldo, tem_seguros, ebitda, v["lucro"])
                for k, x in ind.items() if x is None
            },
        })
    return out


def _motivo(indicador: str, banco: bool, seguros: bool, ebitda: float | None, lucro: float | None) -> str:
    """Por que o indicador ficou vazio. Prejuízo não é "sem dado": é notícia."""
    if banco and indicador != "CAIXA_SOBRE_LUCRO":
        return "balanço no formato de banco: dívida e margem não se aplicam"
    if indicador == "DIV_LIQ_EBITDA" and seguros:
        return "tem seguradora: o caixa inclui reservas de segurados. Use a dívida bruta / EBITDA"
    if indicador.startswith("DIV_"):
        if ebitda is not None and ebitda <= 0:
            return "EBITDA negativo em 12 meses: não há geração para comparar com a dívida"
    if indicador == "CAIXA_SOBRE_LUCRO" and lucro is not None and lucro <= 0:
        return "prejuízo em 12 meses: não há lucro para comparar com o caixa"
    return "faltam demonstrações para fechar 12 meses"


def _pct(x: float | None) -> float | None:
    return None if x is None else x * 100


def coletar(codigos: set[str], hoje: date | None = None) -> dict[str, list[dict]]:
    """Baixa o necessário e calcula os indicadores de cada empresa (código CVM)."""
    hoje = hoje or date.today()
    juntos: dict[str, dict] = {c: {} for c in codigos}
    # DFP do ano corrente não existe ainda; do ano passado só sai até março, daí
    # os dois anos anteriores. A ordem importa: o documento mais novo prevalece.
    for doc, ano in (("DFP", hoje.year - 2), ("ITR", hoje.year - 1), ("DFP", hoje.year - 1), ("ITR", hoje.year)):
        try:
            with _baixar(doc, ano) as arq:
                lido = ler_demonstracoes(arq, codigos)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                log.info(f"{doc} {ano} ainda não publicado")
                continue
            raise
        for codigo, periodos in lido.items():
            for chave, campos in periodos.items():
                juntos[codigo].setdefault(chave, {}).update(campos)
    return {c: calcular_indicadores(d) for c, d in juntos.items()}
