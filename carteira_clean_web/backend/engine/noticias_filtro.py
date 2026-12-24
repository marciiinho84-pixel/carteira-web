"""
engine/noticias_filtro.py — O que buscar para cada ativo e o que é dele.

Empresa: vale a manchete que cita o código ou o nome pelo qual ela é conhecida.
Fundo, título e aplicação não têm nome em manchete: vale o assunto que mexe com
eles (o preço do ouro, a regra da LCI, a taxa do Tesouro prefixado).

Nada passa sem casar. Antes, quando o filtro ia descartar tudo, a lista entrava
inteira, e era assim que futebol aparecia na WEGE3.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# nomes de manchete, quando o registro oficial não ajuda
_NOMES = {
    "WEGE3": ("WEG",), "PETR4": ("Petrobras",), "AXIA3": ("Axia", "Eletrobras"), "PRIO3": ("PRIO", "PetroRio"), "EMBJ3": ("Embraer",),
    "ALOS3": ("Allos",), "POMO4": ("Marcopolo",), "CSMG3": ("Copasa",), "PLPL3": ("Plano&Plano", "Plano & Plano"),
    "RDOR3": ("Rede D'Or", "Rede Dor"), "ITUB3": ("Itaú Unibanco", "Itaú"), "SEER3": ("Ser Educacional",), "MDNE3": ("Moura Dubeux",),
    "TTEN3": ("3tentos", "Três Tentos"), "AZZA3": ("Azzas",), "MATD3": ("Mater Dei",), "AURA33": ("Aura Minerals",),
    "ROXO34": ("Nubank", "Nu Holdings"), "INBR32": ("Banco Inter", "Inter&Co"), "ASML34": ("ASML",), "D1EL34": ("Dell",), "G1LW34": ("Corning",),
    "IBMB34": ("IBM",), "M2PM34": ("MP Materials",), "MSFT34": ("Microsoft",), "NOKI34": ("Nokia",), "S2GM34": ("Sigma Lithium",),
}


CENARIO = "CENARIO"  # não é ativo: as notícias macro que formam a opinião dele

# marcas de consumo: sem isto, a busca traz teste de celular e dica de aplicativo
_CONSUMO = {"MSFT34", "NOKI34", "D1EL34", "IBMB34", "ROXO34", "INBR32", "ITUB3", "G1LW34"}
_CONTEXTO = "(ações OR resultado OR lucro OR receita OR contrato OR aquisição OR investidores OR dividendos OR analistas OR demissões OR processo)"


@dataclass(frozen=True)
class Assunto:
    descricao: str        # o que o especialista precisa saber
    busca: str            # consulta no Google News
    exige: str            # a manchete tem de casar com isto...
    recusa: str = r"(?!)"  # ...e não com isto


_MERCADO = r"pre[cç]o|cota[cç][aã]o|on[cç]a|recorde|sob[ea]|ca[ií]|alta|queda|avan[cç]a|recua|bancos? centra|investi|demanda|oferta|fundos?|etf|contratos?|mineradora"
_ASSUNTOS = {
    "CENARIO": Assunto(
        "cenário econômico",
        '"Banco Central" juros OR Copom OR Selic OR IPCA OR "dólar fecha" OR "Ibovespa fecha" OR "pacote fiscal" OR "Federal Reserve" OR "petróleo Brent" OR PIB',
        r"\bselic\b|copom|banco central|\bbc\b|\bjuros\b|\bipca\b|infla[cç][aã]o|d[oó]lar|c[aâ]mbio|fiscal|arcabou[cç]o|d[ií]vida p[uú]blica|\bpib\b|recess|desemprego|"
        r"ibovespa|\bfed\b|federal reserve|powell|treasur|wall street|nasdaq|s&p ?500|tarifa|petr[oó]leo|brent|opep|min[eé]rio|china|balan[cç]a comercial|fazenda|reforma tribut",
        r"empr[eé]stimo consignado|como investir|simulador|hor[oó]scopo|concurso p[uú]blico",
    ),
    "OURO": Assunto("fundo que acompanha o preço do ouro", '"preço do ouro" OR "ouro fecha" OR "ouro sobe" OR "ouro cai" OR "onça de ouro"',
                    rf"\bouro\b.*(?:{_MERCADO})|(?:{_MERCADO}).*\bouro\b", r"medalha|conquist|campeonato|pr[eê]mio|leil[oõ]|mina de ouro|caixa de|ouro preto|ouro branco|joia|roub|furt|garimp|receita|copa|ol[ií]mp|jubileu|bodas|feij"),
    "PRATA": Assunto("fundo que acompanha o preço da prata", '"preço da prata" OR "prata sobe" OR "prata cai" OR "onça de prata"',
                     rf"\bprata\b.*(?:{_MERCADO})|(?:{_MERCADO}).*\bprata\b", r"medalha|copacabana|rio da prata|la plata|joia|roub|copa|ol[ií]mp"),
    "URANIO": Assunto("fundo de mineradoras de urânio e energia nuclear", 'urânio preço OR urânio mineradora OR "energia nuclear" investimento',
                      r"\bur[aâ]nio\b|energia nuclear|cameco|kazatomprom", r"\bir[aã]\b|enriquec|bomba|m[ií]ssil|aiea"),
    "DEFESA": Assunto("fundo de empresas americanas de defesa e aviação", '"setor de defesa" ações OR Lockheed OR "RTX" OR "GE Aerospace" OR Boeing ações',
                      r"lockheed|\brtx\b|raytheon|northrop|general dynamics|ge aerospace|boeing|(?:setor|ind[uú]stria|or[cç]amento|a[cç][oõ]es) d[ae] defesa"),
    "ROBOTICA": Assunto("fundo de empresas de robótica e inteligência artificial", 'robótica ações OR "robôs" indústria OR Nvidia robótica OR Fanuc OR Keyence',
                        r"rob[oó]tica|rob[oô]s? (?:human|industr)|fanuc|keyence|intuitive surgical|\babb\b"),
    "ETHEREUM": Assunto("fundo que acompanha a criptomoeda ethereum", "ethereum preço", r"\bethereum\b|\bether\b|\beth\b"),
    "SMALL": Assunto("fundo do índice de empresas pequenas da B3", '"small caps" OR SMLL', r"small caps?|\bsmll\b|\bsmal11\b"),
    "IDIV": Assunto("fundo do índice de dividendos da B3", 'IDIV OR "índice de dividendos"', r"\bidiv\b|[ií]ndice (?:de )?dividendos|\bdivo11\b"),
    "LCI": Assunto("LCI, letra de crédito imobiliário isenta de imposto", 'LCI LCA imposto OR "letra de crédito imobiliário" OR LCI rentabilidade',
                   r"\blcis?\b|letras? de cr[eé]dito imobili[aá]rio"),
    "PREFIXADO": Assunto("título do Tesouro prefixado, que perde valor quando os juros futuros sobem",
                         '"Tesouro prefixado" OR "juros futuros" OR "taxas prefixadas" OR "taxas do Tesouro Direto"',
                         r"prefixad|juros futuros|tesouro direto|curva de juros"),
    "RENDA_MAIS": Assunto("Tesouro RendA+, título longo corrigido pelo IPCA, que perde valor quando os juros reais sobem",
                          '"Tesouro RendA+" OR "Tesouro IPCA+" OR "juros reais" OR "NTN-B"', r"renda ?\+|ipca ?\+|ntn-?b|juros? rea(?:l|is)"),
}
_ASSUNTO_DO_ATIVO = {
    CENARIO: "CENARIO",
    "CAIXA OURO": "OURO", "BSLV39": "PRATA", "BURA39": "URANIO", "BAER39": "DEFESA", "BOTZ39": "ROBOTICA", "ETHE11": "ETHEREUM",
    "SMAL11": "SMALL", "DIVO11": "IDIV", "CAIXA LCI": "LCI", "PREFIXADO 2032": "PREFIXADO", "C6 RENDA+": "RENDA_MAIS",
}

_GENERICAS = {
    "banco", "cia", "companhia", "grupo", "empresa", "rede", "hospital", "construtora", "energia", "energisa", "saneamento", "centrais", "industrias", "sao",
    "santa", "nova", "global", "brasil", "ishares", "hashdex", "participacoes", "holding", "usinas", "tres", "plano", "moura", "ser", "tecnologia", "minas",
}
_SUFIXOS = re.compile(r"\b(s\.?/?a\.?|ltda|inc|corp|plc|holdings?|participa[cç][oõ]es|co)\b\.?", re.I)

_LOTERIA = re.compile(r"\b(quina|lotof[aá]cil|mega-?sena|lotomania|dezenas sorteadas|n[uú]meros sorteados|pr[oó]ximo concurso)\b", re.I)


def _plano(txt: str) -> str:
    txt = txt.replace("’", "'").replace("‘", "'").replace("`", "'")
    return unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()


def sem_fonte(titulo: str) -> str:
    """O Google cola o veículo no fim; "3tentos Notícias" não é a 3tentos."""
    return titulo.rsplit(" - ", 1)[0]


def assunto(ticker: str) -> Assunto | None:
    t = ticker.upper()
    chave = _ASSUNTO_DO_ATIVO.get(t)
    if chave is None and re.search(r"\bLCI\b|\bLCA\b", t):
        chave = "LCI"
    if chave is None and "PREFIXADO" in t:
        chave = "PREFIXADO"
    if chave is None and re.search(r"RENDA ?\+|IPCA", t):
        chave = "RENDA_MAIS"
    if chave is None and "OURO" in t:
        chave = "OURO"
    return _ASSUNTOS.get(chave)


def nomes(ticker: str, registro: str | None) -> tuple[str, ...]:
    """Nome de manchete. Sem ele na tabela, sai do registro: a primeira palavra,
    ou as duas primeiras quando a primeira é comum demais."""
    t = ticker.upper()
    if t in _NOMES:
        return _NOMES[t]
    palavras = re.findall(r"[^\W_]+(?:&[^\W_]+)?", _SUFIXOS.sub(" ", registro or ""))
    if not palavras or _plano(palavras[0]).upper() == t:
        return ()
    comum = _plano(palavras[0]).lower() in _GENERICAS or len(palavras[0]) < 5
    if comum and len(palavras) < 2:
        return ()
    return (" ".join(palavras[:2] if comum else palavras[:1]).title(),)


def _tem_codigo(ticker: str) -> bool:
    return re.fullmatch(r"[A-Z0-9]{4}\d{1,2}", ticker.upper()) is not None


def pesquisavel(ticker: str) -> bool:
    return assunto(ticker) is not None or _tem_codigo(ticker)


def consulta(ticker: str, registro: str | None) -> str | None:
    a = assunto(ticker)
    if a:
        return f"({a.busca}) when:2d"
    if not _tem_codigo(ticker):
        return None
    ns = nomes(ticker, registro)
    if ticker.upper() in _CONSUMO:
        return f"({' OR '.join(f'{chr(34)}{n}{chr(34)}' for n in ns)}) {_CONTEXTO} when:2d"
    return " OR ".join([*(f'"{n}"' for n in ns), ticker.upper()]) + " when:2d"


def descricao(ticker: str, registro: str | None) -> str:
    a = assunto(ticker)
    return a.descricao if a else ", ".join(nomes(ticker, registro)) or ticker


def relevante(titulo: str, ticker: str, registro: str | None) -> bool:
    if _LOTERIA.search(titulo) or re.search(r"\bvs\.? ", sem_fonte(titulo)):  # "Nokia 3310 vs ..."
        return False
    t = _plano(sem_fonte(titulo))
    a = assunto(ticker)
    if a:
        return bool(re.search(_plano_regex(a.exige), t, re.I)) and not re.search(_plano_regex(a.recusa), t, re.I)
    if _tem_codigo(ticker) and re.search(rf"\b{ticker[:4]}\d{{1,2}}\b", t, re.I):
        return True
    for n in nomes(ticker, registro):
        p = _plano(n)
        # sigla curta só em maiúsculas: "weg" em alemão, "prio" em sueco
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(p)}(?![A-Za-z0-9])", t, 0 if len(p) <= 4 and p.isupper() else re.I):
            return True
        if len(p) <= 4 and re.search(rf"(?<![A-Za-z0-9]){re.escape(p.title())}(?![A-Za-z0-9])", t):
            return True
    return False


def _plano_regex(r: str) -> str:
    """As regras são escritas com acento; a manchete é comparada sem."""
    return re.sub(r"\[(.)(.)\]", lambda m: m.group(1) if _plano(m.group(2)) == m.group(1) else m.group(0), r)


def mesma_noticia(a: str, b: str) -> bool:
    """Semelhança por palavras: a rede de segurança quando o especialista não roda."""
    pa, pb = ({w for w in re.findall(r"[a-z0-9]{4,}", _plano(sem_fonte(x)).lower())} for x in (a, b))
    return bool(pa and pb) and len(pa & pb) / min(len(pa), len(pb)) >= 0.5
