"""
engine/indicadores_bcb.py — Indicadores de bancos, pelo IF.data do Banco Central.

Dívida e EBITDA não descrevem um banco. O que derruba uma tese de banco é
rentabilidade (ROE), folga de capital (Basileia) e calote (inadimplência).

Diferenças esperadas em relação ao release: aqui é o conglomerado prudencial no
Brasil, com o lucro contábil. O ROE do Itaú no release é o recorrente gerencial
e sai maior; a inadimplência segue a definição do Banco Central.
"""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

import requests

from .ingestao_utils import get_logger, retry_padrao

log = get_logger("indicadores_bcb")

# ticker → conglomerado prudencial
CONGLOMERADO = {"ITUB3": "C0080099", "ITUB4": "C0080099", "INBR32": "C0080996", "ROXO34": "C0084693"}
_URL = (
    "https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata/"
    "IfDataValores(AnoMes=@A,TipoInstituicao=@T,Relatorio=@R)"
)
_RESUMO, _INSTRUMENTOS = "1", "16"


@retry_padrao
def _baixar(ano_mes: int, relatorio: str, codigos: set[str]) -> list[dict]:
    filtro = " or ".join(f"CodInst eq '{c}'" for c in sorted(codigos))
    # montado à mão: o serviço responde 400 a "@"/"$" codificados e a "+" como espaço
    consulta = quote(f"@A={ano_mes}&@T=1&@R='{relatorio}'&$format=json&$filter={filtro}", safe="@$'=&")
    r = requests.get(f"{_URL}?{consulta}", timeout=60)
    r.raise_for_status()
    return r.json()["value"]


def _trimestres(hoje: date, n: int) -> list[date]:
    fim = date(hoje.year, (hoje.month - 1) // 3 * 3 + 1, 1) - timedelta(days=1)
    out = []
    for _ in range(n):
        out.append(fim)
        fim = date(fim.year, fim.month - 2, 1) - timedelta(days=1)
    return out[::-1]


def _anterior(d: date) -> date:
    return date(d.year, d.month - 2, 1) - timedelta(days=1)


def calcular(contas: dict[date, dict[str, float]]) -> list[dict]:
    """contas: {trimestre: {nome da coluna: valor}} de um conglomerado."""
    # o lucro do IF.data acumula no semestre: junho e dezembro trazem dois trimestres
    lucro_tri: dict[date, float] = {}
    for fim, c in contas.items():
        v = c.get("Lucro Líquido")
        if v is not None and fim.month in (6, 12):
            antes = contas.get(_anterior(fim), {}).get("Lucro Líquido")
            v = v - antes if antes is not None else None
        if v is not None:
            lucro_tri[fim] = v

    out = []
    for fim in sorted(contas):
        c = contas[fim]
        quatro, d = [fim], fim
        for _ in range(3):
            d = _anterior(d)
            quatro.append(d)
        pls = [contas.get(x, {}).get("Patrimônio Líquido") for x in (*quatro, _anterior(d))]
        roe = None
        if all(x in lucro_tri for x in quatro) and None not in pls:
            roe = sum(lucro_tri[x] for x in quatro) / (sum(pls) / len(pls)) * 100
        basileia = c.get("Índice de Basileia")
        carteira, atraso = c.get("Total Geral"), c.get("Inadimplência")
        ind = {
            "ROE": roe,
            "BASILEIA": basileia * 100 if basileia else None,
            "INADIMPLENCIA": atraso / carteira * 100 if carteira and atraso is not None else None,
        }
        # o que o BC ainda não publicou fica de fora: vale o último trimestre divulgado
        out.append({"periodo": fim, **{k: v for k, v in ind.items() if v is not None}, "notas": {}})
    return out


def coletar(tickers: set[str], hoje: date | None = None) -> dict[str, list[dict]]:
    alvo = {t: CONGLOMERADO[t] for t in tickers if t in CONGLOMERADO}
    if not alvo:
        return {}
    codigos = set(alvo.values())
    contas: dict[str, dict[date, dict[str, float]]] = {c: {} for c in codigos}
    # 5 trimestres de indicador mais os 4 anteriores que o ROE de 12 meses usa
    for fim in _trimestres(hoje or date.today(), 9):
        for relatorio in (_RESUMO, _INSTRUMENTOS):
            for x in _baixar(fim.year * 100 + fim.month, relatorio, codigos):
                if x["Saldo"] is not None:
                    contas[x["CodInst"]].setdefault(fim, {})[" ".join(x["NomeColuna"].split())] = float(x["Saldo"])
    return {t: calcular(contas[c])[4:] for t, c in alvo.items()}
