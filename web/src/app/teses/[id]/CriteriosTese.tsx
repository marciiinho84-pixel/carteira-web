"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

type Situacao = "OK" | "ATENCAO" | "ACIONADO" | "SEM_DADO" | "MANUAL";

interface Criterio {
  id: number;
  descricao: string;
  indicador: string | null;
  indicador_nome: string | null;
  origem_dado: string | null;
  unidade: string | null;
  regra: "MAX" | "MIN" | "NAO_SUBIR" | "NAO_CAIR" | null;
  limite: number | null;
  limite_texto: string | null;
  periodos: number;
  justificativa: string | null;
  estado: "PROPOSTO" | "ATIVO";
  situacao: Situacao;
  valor_texto: string;
  periodo_atual: string | null;
  nota: string | null;
  historico: { periodo: string; texto: string }[];
  teria_acionado?: string[] | null;
}

interface Swing {
  entrada: number; saida: number; rsi: number | null; zona: "ENTRADA" | "SAIDA" | "ESPERA" | null;
  macd_acima?: boolean | null; preco?: number; data?: string; hora?: string | null;
}

interface Indicador { codigo: string; nome: string; unidade: string; origem: string }

const SITUACAO: Record<Situacao, { rotulo: string; cor: string }> = {
  OK: { rotulo: "De pé", cor: "var(--positive)" },
  ATENCAO: { rotulo: "Atenção", cor: "var(--warning)" },
  ACIONADO: { rotulo: "Acionado", cor: "var(--negative)" },
  SEM_DADO: { rotulo: "Sem dado", cor: "var(--text-faint)" },
  MANUAL: { rotulo: "Você acompanha", cor: "var(--purple-accent)" },
};

const mono = { fontFamily: "var(--font-plex-mono)" };
const campo = { background: "var(--bg-app)", borderColor: "var(--border)", color: "var(--text-body)" };

function trimestre(iso: string): string {
  const [a, m] = iso.split("-").map(Number);
  // ano fiscal fora do calendário (Dell fecha em outubro): mostra o mês
  if (m % 3 !== 0) return `${["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"][m - 1]}/${String(a).slice(2)}`;
  return `${Math.ceil(m / 3)}T${String(a).slice(2)}`;
}
function lerNumero(txt: string): number {
  const t = txt.trim();
  return t === "" ? NaN : Number(t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t);
}
function regraTexto(c: Criterio): string | null {
  if (!c.regra) return null;
  const base = { MAX: `no máximo ${c.limite_texto}`, MIN: `no mínimo ${c.limite_texto}`, NAO_SUBIR: "não pode subir", NAO_CAIR: "não pode cair" }[c.regra];
  return c.periodos > 1 ? `${base} · aciona com ${c.periodos} resultados seguidos` : base;
}

const ZONA = {
  ENTRADA: { rotulo: "Zona de entrada", cor: "var(--positive)" },
  SAIDA: { rotulo: "Avaliar a saída", cor: "var(--warning)" },
  ESPERA: { rotulo: "Entre os dois pontos", cor: "var(--text-muted)" },
};

function RegraSwing({ s }: { s: Swing }) {
  const z = s.zona ? ZONA[s.zona] : null;
  const [, mes, dia] = (s.data ?? "").split("-");
  return (
    <div className="rounded-lg border p-3 space-y-2" style={{ borderColor: "var(--border-soft)", background: "var(--bg-app)" }}>
      <div className="flex items-start justify-between gap-x-3 gap-y-0.5 flex-wrap">
        <p className="text-sm font-medium" style={{ color: "var(--text-primary)" }}>Sua regra de swing: RSI</p>
        {z && <span className="text-xs font-bold whitespace-nowrap" style={{ color: z.cor }}>● {z.rotulo}</span>}
      </div>
      {s.rsi == null ? (
        <p className="text-xs italic" style={{ color: "var(--text-faint)" }}>Ainda sem leitura. O app confere a cada 30 minutos durante o pregão.</p>
      ) : (
        <>
          <div role="img" aria-label={`RSI ${s.rsi}, entrada em ${s.entrada}, saída em ${s.saida}`} className="relative h-2 rounded-full" style={{ background: "var(--border-soft)" }}>
            <span className="absolute inset-y-0 left-0 rounded-l-full" style={{ width: `${s.entrada}%`, background: "var(--positive)", opacity: 0.35 }} />
            <span className="absolute inset-y-0 right-0 rounded-r-full" style={{ width: `${100 - s.saida}%`, background: "var(--warning)", opacity: 0.35 }} />
            <span className="absolute -top-1 h-4 w-1 rounded" style={{ left: `calc(${s.rsi}% - 2px)`, background: "var(--text-primary)" }} />
          </div>
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            RSI <strong style={{ ...mono, color: "var(--text-primary)" }}>{String(s.rsi).replace(".", ",")}</strong>
            {" "}· entrada em {s.entrada} · saída em {s.saida}
            {s.macd_acima != null && ` · MACD ${s.macd_acima ? "acima" : "abaixo"} do sinal`}
          </p>
          <p className="text-xs" style={{ color: "var(--text-faint)" }}>
            Leitura de {dia}/{mes}{s.hora ? ` às ${s.hora}, preço com ~15 min de atraso` : ", último pregão"}
          </p>
        </>
      )}
    </div>
  );
}

export default function CriteriosTese({ teseId, ticker }: { teseId: number; ticker: string }) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [criterios, setCriterios] = useState<Criterio[] | null>(null);
  const [indicadores, setIndicadores] = useState<Indicador[]>([]);
  const [swing, setSwing] = useState<Swing | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);
  const [ajustando, setAjustando] = useState<number | null>(null);
  const [novoLimite, setNovoLimite] = useState("");
  const [abrirNovo, setAbrirNovo] = useState(false);
  const [novo, setNovo] = useState({ descricao: "", indicador: "", regra: "MAX", limite: "", periodos: "1" });

  const carregar = useCallback(
    () => apiFetch<{ criterios: Criterio[]; indicadores: Indicador[]; swing: Swing | null }>(`/teses/${teseId}/criterios`)
      .then((d) => { setCriterios(d.criterios); setIndicadores(d.indicadores); setSwing(d.swing); })
      .catch((e: unknown) => setErro(e instanceof Error ? e.message : "Erro ao carregar critérios")),
    [teseId],
  );
  useEffect(() => { void carregar(); }, [carregar]);

  async function enviar(caminho: string, method: string, corpo?: unknown): Promise<boolean> {
    setOcupado(true);
    setErro(null);
    try {
      await apiFetch(caminho, { method, ...(corpo ? { body: JSON.stringify(corpo) } : {}) });
      await carregar();
      return true;
    } catch (e: unknown) {
      setErro(e instanceof Error ? e.message : "Erro ao salvar");
      return false;
    } finally {
      setOcupado(false);
    }
  }

  async function aprovarComLimite(c: Criterio) {
    const limite = lerNumero(novoLimite);
    if (Number.isNaN(limite)) { setErro("Informe o limite em número."); return; }
    if (await enviar(`/teses/criterios/${c.id}`, "PATCH", { estado: "ATIVO", limite })) setAjustando(null);
  }

  async function criar() {
    const usaLimite = novo.regra === "MAX" || novo.regra === "MIN";
    const limite = lerNumero(novo.limite);
    if (novo.indicador && usaLimite && Number.isNaN(limite)) { setErro("Informe o limite em número."); return; }
    const corpo = novo.indicador
      ? { descricao: novo.descricao, indicador: novo.indicador, regra: novo.regra, limite: usaLimite ? limite : null, periodos: Number(novo.periodos) }
      : { descricao: novo.descricao };
    if (await enviar(`/teses/${teseId}/criterios`, "POST", corpo)) {
      setAbrirNovo(false);
      setNovo({ descricao: "", indicador: "", regra: "MAX", limite: "", periodos: "1" });
    }
  }

  const propostos = criterios?.filter((c) => c.estado === "PROPOSTO") ?? [];
  const ativos = criterios?.filter((c) => c.estado === "ATIVO") ?? [];
  const pergunta = `Proponha critérios de invalidação para a minha tese de ${ticker} (tese ${teseId}). Deixe gravados como proposta para eu aprovar na tela da tese.`;

  function linha(c: Criterio) {
    const s = SITUACAO[c.situacao];
    const regra = regraTexto(c);
    return (
      <li key={c.id} className="rounded-lg border p-3 space-y-1.5" style={{ borderColor: "var(--border-soft)", background: "var(--bg-app)" }}>
        <div className="flex items-start justify-between gap-x-3 gap-y-0.5 flex-wrap">
          <p className="text-sm font-medium" style={{ color: "var(--text-primary)" }}>{textoSemReais(c.descricao)}</p>
          <span className="text-xs font-bold whitespace-nowrap" style={{ color: s.cor }}>● {s.rotulo}</span>
        </div>
        {c.indicador && (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            {c.indicador_nome}:{" "}
            <strong style={{ ...mono, color: "var(--text-primary)" }}>{c.valor_texto}</strong>
            {c.periodo_atual && c.historico.length > 0 && ` (${trimestre(c.periodo_atual)})`}
            {regra && ` · ${regra}`}
          </p>
        )}
        {c.historico.length > 1 && (
          <p className="text-xs" style={{ ...mono, color: "var(--text-faint)" }}>
            {c.historico.map((h) => `${trimestre(h.periodo)} ${h.texto}`).join("  →  ")}
          </p>
        )}
        {c.teria_acionado && c.indicador !== "SELIC_META" && (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            {c.teria_acionado.length
              ? `No histórico, teria acionado em ${c.teria_acionado.map(trimestre).join(", ")}.`
              : "No histórico disponível, nunca teria acionado."}
          </p>
        )}
        {c.nota && <p className="text-xs italic" style={{ color: "var(--text-faint)" }}>{c.nota}</p>}
        {c.justificativa && <p className="text-xs" style={{ color: "var(--text-muted)" }}>Por quê: {c.justificativa}</p>}
        <div className="flex items-center gap-3 text-xs pt-0.5 flex-wrap">
          {ajustando === c.id ? (
            <>
              <input
                autoFocus aria-label={`Novo limite para ${c.descricao}`} inputMode="decimal" value={novoLimite}
                onChange={(e) => setNovoLimite(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !ocupado) void aprovarComLimite(c); if (e.key === "Escape") setAjustando(null); }}
                className="rounded border px-2 py-1 w-20 text-right" style={{ ...campo, ...mono }}
              />
              <span style={{ color: "var(--text-faint)" }}>{c.unidade}</span>
              <button disabled={ocupado} onClick={() => void aprovarComLimite(c)} className="font-bold hover:underline disabled:opacity-50" style={{ color: "var(--positive)" }}>
                {c.estado === "PROPOSTO" ? "Aprovar com este limite" : "Salvar limite"}
              </button>
              <button onClick={() => setAjustando(null)} className="hover:underline" style={{ color: "var(--text-faint)" }}>cancelar</button>
            </>
          ) : (
            <>
              {c.estado === "PROPOSTO" && (
                <button disabled={ocupado} onClick={() => void enviar(`/teses/criterios/${c.id}`, "PATCH", { estado: "ATIVO" })} className="font-bold hover:underline disabled:opacity-50" style={{ color: "var(--positive)" }}>
                  Aprovar
                </button>
              )}
              {c.limite != null && (
                <button onClick={() => { setAjustando(c.id); setNovoLimite(String(c.limite).replace(".", ",")); setErro(null); }} className="hover:underline" style={{ color: "var(--purple-accent)" }}>
                  Ajustar limite
                </button>
              )}
              {c.estado === "PROPOSTO" ? (
                <button disabled={ocupado} onClick={() => void enviar(`/teses/criterios/${c.id}`, "PATCH", { estado: "RECUSADO" })} className="hover:underline disabled:opacity-50" style={{ color: "var(--text-faint)" }}>
                  Recusar
                </button>
              ) : (
                <button disabled={ocupado} onClick={() => { if (confirm(`Remover o critério "${c.descricao}"?`)) void enviar(`/teses/criterios/${c.id}`, "DELETE"); }} className="hover:underline disabled:opacity-50" style={{ color: "var(--text-faint)" }}>
                  Remover
                </button>
              )}
            </>
          )}
        </div>
      </li>
    );
  }

  return (
    <section className="rounded-xl border px-5 py-5 space-y-4" style={{ borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" }}>
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>Critérios medidos</h2>
          <p className="text-xs" style={{ color: "var(--text-faint)" }}>O que derrubaria a tese. O app confere e avisa na Sala de Comando; a decisão é sua.</p>
        </div>
        <Link href={`/maestro?q=${encodeURIComponent(pergunta)}`} className="text-xs font-semibold rounded-lg px-3 py-1.5" style={{ whiteSpace: "nowrap", background: "var(--purple-accent)", color: "var(--bg-card)" }}>
          🤖 Pedir proposta ao Maestro
        </Link>
      </div>
      {erro && <p className="text-xs" style={{ color: "var(--negative)" }}>{erro}</p>}

      {swing && <RegraSwing s={swing} />}

      {propostos.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider" style={{ color: "var(--warning)" }}>Propostos pelo Maestro — aguardam você</h3>
          <ul className="space-y-2">{propostos.map(linha)}</ul>
        </div>
      )}
      {ativos.length > 0 && <ul className="space-y-2">{ativos.map(linha)}</ul>}
      {criterios && criterios.length === 0 && (
        <p className="text-sm italic" style={{ color: "var(--text-faint)" }}>Nenhum critério medido ainda. Peça uma proposta ao Maestro ou crie o seu.</p>
      )}

      {abrirNovo ? (
        <div className="rounded-lg border p-3 space-y-2 text-sm" style={{ borderColor: "var(--border-soft)" }}>
          <input value={novo.descricao} onChange={(e) => setNovo({ ...novo, descricao: e.target.value })} aria-label="Descrição do critério" placeholder="Ex.: Dívida acima de 2x o EBITDA" className="w-full rounded border px-2 py-1.5" style={campo} />
          <div className="flex flex-wrap gap-2 items-center">
            <select value={novo.indicador} onChange={(e) => setNovo({ ...novo, indicador: e.target.value, periodos: "1", regra: "MAX" })} aria-label="Indicador" className="rounded border px-2 py-1.5" style={campo}>
              <option value="">Eu mesmo acompanho</option>
              {indicadores.map((i) => <option key={i.codigo} value={i.codigo}>{i.nome}</option>)}
            </select>
            {novo.indicador && (
              <>
                <select value={novo.regra} onChange={(e) => setNovo({ ...novo, regra: e.target.value })} aria-label="Regra" className="rounded border px-2 py-1.5" style={campo}>
                  <option value="MAX">no máximo</option>
                  <option value="MIN">no mínimo</option>
                  {novo.indicador !== "RESULTADO_POSICAO" && <option value="NAO_SUBIR">não pode subir</option>}
                  {novo.indicador !== "RESULTADO_POSICAO" && <option value="NAO_CAIR">não pode cair</option>}
                </select>
                {(novo.regra === "MAX" || novo.regra === "MIN") && (
                  <span className="flex items-center gap-1">
                    <input value={novo.limite} onChange={(e) => setNovo({ ...novo, limite: e.target.value })} aria-label="Limite" inputMode="decimal" className="rounded border px-2 py-1.5 w-20 text-right" style={{ ...campo, ...mono }} />
                    <span style={{ color: "var(--text-faint)" }}>{indicadores.find((i) => i.codigo === novo.indicador)?.unidade}</span>
                  </span>
                )}
                {novo.indicador !== "RESULTADO_POSICAO" && (
                  <select value={novo.periodos} onChange={(e) => setNovo({ ...novo, periodos: e.target.value })} aria-label="Resultados seguidos" className="rounded border px-2 py-1.5" style={campo}>
                    {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n === 1 ? "aciona no 1º resultado" : `aciona com ${n} seguidos`}</option>)}
                  </select>
                )}
              </>
            )}
          </div>
          <div className="flex gap-3 text-xs">
            <button disabled={ocupado || !novo.descricao.trim()} onClick={() => void criar()} className="font-bold hover:underline disabled:opacity-50" style={{ color: "var(--positive)" }}>Criar critério</button>
            <button onClick={() => setAbrirNovo(false)} className="hover:underline" style={{ color: "var(--text-faint)" }}>cancelar</button>
          </div>
        </div>
      ) : (
        <button onClick={() => { setAbrirNovo(true); setErro(null); }} className="text-xs hover:underline" style={{ color: "var(--purple-accent)" }}>+ Criar critério</button>
      )}
    </section>
  );
}
