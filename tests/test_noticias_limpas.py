"""tests/test_noticias_limpas.py — Notícia do que ele tem e do cenário, sem ruído
nem repetição. Títulos reais de dezembro de 2026."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.db.models import Base, Noticia, ObservacaoFeed, Tese, UsoIA, VarreduraEstado, WatchlistItem
from carteira_clean_web.backend.engine import noticias_filtro as f, noticias_triagem as tg, varredura_feed as vf, vigia as vg

AGORA = datetime.utcnow()


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    with patch("carteira_clean_web.backend.engine.taxonomia.nome_empresa", return_value=None):
        yield s
    s.close()


@pytest.mark.parametrize("ticker,titulo,fica", [
    ("WEGE3", "Zenit pode acionar a justiça por conta de Yuri Alberto e Corinthians - Howl.link", False),
    ("WEGE3", "Bemobi aprova JCP de R$ 24 milhões - ativovirtual.com.br", False),
    ("WEGE3", "WEG aprova JCP de R$ 400 milhões - SpaceMoney", True),
    ("WEGE3", "Der Weg zum Erfolg - Spiegel", True),  # raro: fica para o especialista
    ("AXIA3", "CPFL Energia (CPFE3) anuncia dividendos - ativovirtual.com.br", False),
    ("RDOR3", "Rede D’Or vai pagar R$ 0,18 por ação em JCP - SpaceMoney", True),
    ("TTEN3", "Safra de milho cresce - 3tentos Notícias", False),
    ("PRIO3", "Prio3 dividendos: R$ 1,15 bi - NCNews", True),
    ("CAIXA OURO", "Ouro fecha em leve alta de 0,12%, a US$ 3.801,80 por onça-troy - BM&C", True),
    ("CAIXA OURO", "Atleta de Bento Gonçalves conquista ouro em campeonato de jiu-jitsu - X", False),
    ("CAIXA LCI", "LCI e LCA terão imposto de renda de 5% a partir de 2027 - Seu Crédito Digital", True),
    ("PREFIXADO 2032", "Tesouro Direto: taxas recuam, mas Prefixado 2032 ainda supera 14% - Acionista", True),
    ("C6 RENDA+", "Tesouro IPCA+ paga 7,2% de juro real - Estadão", True),
    ("BURA39", "Preço do urânio sobe com novas usinas - Valor", True),
    ("BURA39", "Irã retoma enriquecimento de urânio - G1", False),
    ("CENARIO", "Copom mantém Selic em 13,75% e cita pacote fiscal - Valor", True),
    ("CENARIO", "Inflação recua em dezembro, mostra IPCA-15 - G1", True),
    ("CENARIO", "Corinthians anuncia novo técnico - ge", False),
])
def test_filtro(ticker, titulo, fica):
    assert f.relevante(titulo, ticker, None) is fica


def test_acompanha_tudo_que_ele_tem_inclusive_lci_e_o_cenario(db):
    db.add_all([WatchlistItem(ticker="RDOR3", data_adicao=date.today(), ativo=1), WatchlistItem(ticker="SAPR11", data_adicao=date.today(), ativo=0),
                Tese(ticker="PRIO3", racional="x", data_criacao=date.today(), status="ATIVA")])
    db.commit()
    p = lambda q, c=0: SimpleNamespace(qtd=q, custo_total=c)
    g = {"composite": "Gerida"}
    estado = {"ativos": {"WEGE3": g, "CAIXA LCI": g, "CAIXA OURO": g, "VEND3": g, "CAIXA FIC FUNC": g, "FUNCEF": {"composite": "FUNCEF"}},
              "posicoes": {"WEGE3": p(10, 100), "CAIXA LCI": p(0, 100), "CAIXA OURO": p(5, 10), "VEND3": p(0), "CAIXA FIC FUNC": p(9, 9), "FUNCEF": p(9, 9)}}
    assert vf.tickers_de_noticia(db, estado) == ["CENARIO", "CAIXA LCI", "CAIXA OURO", "PRIO3", "RDOR3", "WEGE3"]


# ─── Especialista ───────────────────────────────────────────────────────────

def _n(db, ticker, *titulos, **k):
    xs = [Noticia(ticker=ticker, titulo=t, fonte="X", url="u", publicado_em=AGORA, coletado_em=AGORA, **k) for t in titulos]
    db.add_all(xs); db.commit()
    return [x.id for x in xs]


def _ia(**r):
    def g(modelo, sistema, conteudo, origem, esquema):
        g.pedidos.append(conteudo)
        return {"fatos": [], "ja_vistas": [], "ruido": [], **r}
    g.pedidos = []
    return g


def test_junta_repetidas_e_marca_ruido(db):
    a, b, c = _n(db, "PRIO3", "PRIO aprova dividendos", "PRIO3 paga R$ 1,46", "Prio em sueco")
    d, = _n(db, "WEGE3", "WEG compra fábrica")
    ia = _ia(fatos=[{"id": a, "repetidas": [b, d, 999], "resumo": "PRIO aprova dividendos.", "importancia": 3}, {"id": 999, "repetidas": [], "resumo": "x", "importancia": 1}], ruido=[c, a])
    assert tg.triar(db, ia) == {"lidas": 4, "fatos": 1}
    assert {x.id: x.triagem for x in db.query(Noticia)} == {a: "FATO", b: "REPETIDA", c: "RUIDO", d: None}  # de outro ativo, não some
    assert f"{d} | WEGE3 | WEG compra fábrica" in ia.pedidos[0]
    tg.triar(db, ia)
    assert "PRIO3: PRIO aprova dividendos." in ia.pedidos[1] or f"{a} |" not in ia.pedidos[1]


@pytest.mark.parametrize("erro", [vg.FalhaIA("x"), vg.SemCredito("x")])
def test_se_a_ia_falha_a_noticia_segue_sem_repeticao(db, erro):
    _n(db, "PRIO3", "PRIO aprova recompra e dividendos bilionários - A", "PRIO aprova dividendos bilionários e recompra - B", "PRIO descobre novo campo de petróleo - C")

    def ia(*a):
        raise erro
    tg.triar(db, ia)
    assert vf._varrer_noticias(db, ["PRIO3"]) == 2


def test_teto_do_mes_nao_chama_a_ia(db):
    _n(db, "PRIO3", "PRIO algo"); db.add(UsoIA(criado_em=AGORA, origem="x", modelo="m", tokens_entrada=1, tokens_saida=1, custo_usd=1, custo_brl=150)); db.commit()
    ia = _ia(); tg.triar(db, ia)
    assert ia.pedidos == []


def test_lotes_nao_separam_o_mesmo_ativo(db):
    for t in ("AAAA3", "BBBB3"):
        _n(db, t, *(f"{t} fato {i}" for i in range(60)))  # vão os 40 mais recentes
    ia = _ia(); tg.triar(db, ia)
    assert len(ia.pedidos) == 2 and "BBBB3" not in ia.pedidos[0] and "AAAA3" not in ia.pedidos[1]


# ─── Sala de Comando ────────────────────────────────────────────────────────

def test_sala_recebe_so_os_fatos_e_o_cenario_sem_ativo(db):
    a, = _n(db, "PRIO3", "PRIO aprova dividendos - Site", triagem="FATO", resumo="PRIO pagará R$ 1,46 por ação.")
    _n(db, "PRIO3", "repetida", triagem="REPETIDA"); _n(db, "PRIO3", "ruido", triagem="RUIDO")
    _n(db, "CENARIO", "Copom corta Selic - Valor")
    assert vf._varrer_noticias(db, ["CENARIO", "PRIO3"]) == 2 and vf._varrer_noticias(db, ["CENARIO", "PRIO3"]) == 0
    r = {o.conteudo: o.ativo for o in db.query(ObservacaoFeed)}
    assert r == {"PRIO3: PRIO pagará R$ 1,46 por ação. (X)": "PRIO3", "Cenário: Copom corta Selic (X)": None}


def test_sala_mostra_as_principais_e_o_resto_fica_guardado(db):
    for i in range(6):
        _n(db, "PRIO3", f"PRIO fato {i}", triagem="FATO", resumo=f"fato {i}", importancia=[2, 1, 3, 2, 3, 2][i])
    _n(db, "CENARIO", *(f"Copom assunto{i} diferente{i}" for i in range(10)), triagem="FATO", importancia=3)
    assert vf._varrer_noticias(db, ["CENARIO", "PRIO3"]) == 3 + 8
    r = {o.conteudo for o in db.query(ObservacaoFeed).filter_by(ativo="PRIO3")}
    ultimo = db.query(ObservacaoFeed).order_by(ObservacaoFeed.id.desc()).first()
    assert db.query(Noticia).get(ultimo.referencia_id).importancia == 3  # no topo da Sala
    assert r == {"PRIO3: fato 2 (X)", "PRIO3: fato 4 (X)", "PRIO3: fato 5 (X)"} and db.query(Noticia).filter_by(triagem="FATO").count() == 16


def test_comparacao_de_aparelho_nao_e_noticia():
    assert not f.relevante("Motorola C140 vs Nokia 208 - TudoCelular.com", "NOKI34", None)
    assert "resultado" in f.consulta("NOKI34", None) and "resultado" not in f.consulta("WEGE3", None)


def test_limpeza_tira_o_acumulado_uma_vez_sem_apagar(db):
    ids = _n(db, "WEGE3", "Zenit pode acionar a justiça - Y", "WEG compra fábrica nos EUA - Y", "WEG compra fábrica nos EUA hoje - Z")
    v, = _n(db, "WEGE3", "WEG antiga - Y")
    db.add_all([ObservacaoFeed(categoria="NOTICIA", ativo="WEGE3", conteudo="x", referencia_id=i, criado_em=AGORA) for i in ids]
               + [ObservacaoFeed(categoria="NOTICIA", conteudo="v", referencia_id=v, criado_em=AGORA - timedelta(days=9)), ObservacaoFeed(categoria="RSI", conteudo="r", criado_em=AGORA - timedelta(days=9))])
    db.commit()
    vf._varrer_noticias(db, ["WEGE3"]); db.commit()
    vis = [(o.categoria, o.referencia_id) for o in db.query(ObservacaoFeed).filter(ObservacaoFeed.visualizado_em.is_(None))]
    assert vis == [("NOTICIA", ids[2]), ("RSI", None)] and db.query(Noticia).count() == 4
    assert db.query(VarreduraEstado).filter_by(chave="limpeza:v1").one().valor == "3" and vf._limpar_noticias_antigas(db, ["WEGE3"]) == 0
