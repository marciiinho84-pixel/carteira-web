"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Nav from "@/components/Nav";
import { apiFetch, clearToken, reais } from "@/lib/api";
import { useRefreshSignal } from "@/lib/refresh-context";
import { useValoresOcultos } from "@/lib/valores";

interface TipoAviso {
  categoria: string; enviados: number; avaliados: number;
  util: number; mudou: number; ruido: number; tarde: number; pct_bons: number | null;
}
interface Resumo {
  total: number; com_ganho: number; com_perda: number;
  ganho_medio_pct: number | null; perda_media_pct: number | null; ganho_sobre_perda: number | null;
  dias_ganho: number | null; dias_perda: number | null;
  comparaveis: number; venceram_indice: number; diferenca_total: number | null; resultado_total: number;
}
interface Ciclo {
  ticker: string; bloco: string; indice: string; inicio: string; fim: string | null; aberta: boolean; dias: number;
  resultado: number; resultado_pct: number; indice_pct: number | null; diferenca: number | null;
}
interface PlacarRadar {
  semanas: number;
  grupos: { grupo: string; total: number; completas: number; venceram: number; diferenca_media_pct: number | null }[];
}
interface Placares {
  radar: PlacarRadar;
  avisos: { dias: number; avaliados: number; amostra_minima: number; tipos: TipoAviso[] };
  decisoes: { amostra_minima: number; geral: Resumo; abertas: Resumo; encerradas: Resumo; blocos: ({ bloco: string } & Resumo)[]; itens: Ciclo[] } | null;
}

const AVISO: Record<string, string> = {
  ALERTA: "Alertas", TESE: "Teses", IPS: "Política de investimento", TECNICO: "Técnico", FUNDAMENTALISTA: "Fundamentos",
  NOTICIA: "Notícias", MACRO: "Cenário", DOCUMENTO: "Documentos", RSI: "RSI", ALVO: "Preço de entrada", RADAR: "Radar",
};
const BLOCO: Record<string, string> = {
  SWING_TRADE: "Swing Trade", GROWTH: "Growth", DEFENSIVOS: "Defensivos", FORA_IPS: "Fora da política",
};

const cartao = { borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" };
const mono = { fontFamily: "var(--font-plex-mono)" };
const cor = (n: number | null) => (n == null ? "var(--text-muted)" : n >= 0 ? "var(--positive)" : "var(--negative)");
const pct = (n: number | null) => (n == null ? "—" : `${n > 0 ? "+" : ""}${n.toFixed(1).replace(".", ",")}%`);
const dia = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit", year: "2-digit" });

function Numero({ nome, valor, detalhe, tom }: { nome: string; valor: string; detalhe?: string; tom?: string }) {
  return (
    <div>
      <p className="text-xs" style={{ color: "var(--text-muted)" }}>{nome}</p>
      <p className="text-lg font-semibold" style={{ ...mono, color: tom ?? "var(--text-primary)" }}>{valor}</p>
      {detalhe && <p className="text-xs" style={{ color: "var(--text-muted)" }}>{detalhe}</p>}
    </div>
  );
}

export default function PaginaPlacares() {
  useValoresOcultos(); // redesenha quando o olho muda
  const router = useRouter();
  const { refreshKey } = useRefreshSignal();
  const [dados, setDados] = useState<Placares | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [todos, setTodos] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem("carteira_token")) { router.replace("/login"); return; }
    apiFetch<Placares>("/placares").then(setDados).catch((e: Error) => {
      if (e.message.includes("401")) { clearToken(); router.replace("/login"); return; }
      setErro(e.message);
    });
  }, [router, refreshKey]);

  const d = dados?.decisoes;
  const g = d?.geral;
  const comparaveis = d?.itens.filter((c) => c.diferenca != null) ?? [];
  const lista = todos ? d?.itens ?? [] : [...comparaveis.slice(-5).reverse(), ...comparaveis.slice(0, Math.max(0, Math.min(5, comparaveis.length - 5))).reverse()];

  return (
    <div className="flex min-h-screen" style={{ background: "var(--bg-app)", color: "var(--text-body)" }}>
      <Nav />
      <main className="flex-1 min-w-0 px-4 py-6 md:px-8 space-y-5">
        <h1 className="text-2xl font-semibold" style={{ color: "var(--text-primary)", fontFamily: "var(--font-source-serif)" }}>Placares</h1>
        {erro && <p role="alert" className="text-sm" style={{ color: "var(--negative)" }}>{erro}</p>}
        {!dados && !erro && <div className="animate-pulse h-64 rounded-xl" style={{ background: "var(--bg-card)" }} />}

        {dados && (
          <section className="rounded-xl border px-5 py-5 space-y-4" style={cartao}>
            <div>
              <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>Suas decisões</h2>
              <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>
                Cada ativo contra pôr o mesmo dinheiro, nos mesmos dias, no índice do bloco. Inclui posições abertas e proventos.
                Só renda variável, sem FUNCEF.
              </p>
            </div>
            {!d || !g || g.total === 0 ? (
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>Ainda não há decisões para medir. Se a carteira está vazia, clique em Recalcular.</p>
            ) : (
              <>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <Numero nome="Venceram o índice" valor={`${g.venceram_indice} de ${g.comparaveis}`}
                    detalhe={g.diferenca_total == null ? undefined : `${reais(g.diferenca_total)} contra o índice`} tom={cor(g.diferenca_total)} />
                  <Numero nome="Com ganho" valor={`${g.com_ganho} de ${g.total}`} detalhe={`${d.abertas.total} abertas, ${d.encerradas.total} encerradas`} />
                  <Numero nome="Ganho médio" valor={pct(g.ganho_medio_pct)} detalhe={g.dias_ganho == null ? undefined : `${g.dias_ganho} dias em média`} tom={cor(g.ganho_medio_pct)} />
                  <Numero nome="Perda média" valor={pct(g.perda_media_pct)} detalhe={g.dias_perda == null ? undefined : `${g.dias_perda} dias em média`} tom={cor(g.perda_media_pct)} />
                </div>
                <ul className="text-sm space-y-1">
                  {([["Encerradas", d.encerradas], ["Ainda abertas", d.abertas]] as const).map(([nome, r]) => (
                    <li key={nome}>
                      <strong>{nome}:</strong> {r.venceram_indice} de {r.comparaveis} venceram o índice
                      {r.diferenca_total != null && <> · <span className="whitespace-nowrap" style={{ ...mono, color: cor(r.diferenca_total) }}>{reais(r.diferenca_total)}</span></>}
                    </li>
                  ))}
                </ul>
                {g.comparaveis < d.amostra_minima && (
                  <p className="text-xs" style={{ color: "var(--warning)" }}>
                    Só {g.comparaveis} decisões comparáveis. Com menos de {d.amostra_minima}, o resultado pode ser sorte ou azar.
                  </p>
                )}
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="text-left text-xs" style={{ color: "var(--text-muted)" }}>
                        <th className="py-1.5 pr-4 font-medium">Bloco</th><th className="py-1.5 pr-4 font-medium text-right">Venceram</th>
                        <th className="py-1.5 pr-4 font-medium text-right">Ganho médio</th><th className="py-1.5 pr-4 font-medium text-right">Perda média</th>
                        <th className="py-1.5 font-medium text-right">Contra o índice</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.blocos.map((b) => (
                        <tr key={b.bloco} className="border-t" style={{ borderColor: "var(--border-soft)" }}>
                          <td className="py-2 pr-4 whitespace-nowrap">{BLOCO[b.bloco] ?? b.bloco}</td>
                          <td className="py-2 pr-4 text-right whitespace-nowrap" style={mono}>{b.venceram_indice} de {b.comparaveis}</td>
                          <td className="py-2 pr-4 text-right" style={{ ...mono, color: cor(b.ganho_medio_pct) }}>{pct(b.ganho_medio_pct)}</td>
                          <td className="py-2 pr-4 text-right" style={{ ...mono, color: cor(b.perda_media_pct) }}>{pct(b.perda_media_pct)}</td>
                          <td className="py-2 text-right whitespace-nowrap" style={{ ...mono, color: cor(b.diferenca_total) }}>{b.diferenca_total == null ? "—" : reais(b.diferenca_total)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div>
                  <h3 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                    {todos ? "Todas as decisões" : "As que mais ajudaram e as que mais custaram"}
                  </h3>
                  <ul className="mt-1">
                    {lista.map((c) => (
                      <li key={`${c.ticker}-${c.inicio}`} className="border-t py-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 text-sm" style={{ borderColor: "var(--border-soft)" }}>
                        <span>
                          <Link href={`/ativos/${c.ticker}`} className="font-semibold hover:underline" style={{ ...mono, color: "var(--text-primary)" }}>{c.ticker}</Link>
                          <span className="text-xs ml-2" style={{ color: "var(--text-muted)" }}>
                            {dia(c.inicio)} {c.fim ? `a ${dia(c.fim)}` : "até hoje"} · {c.dias} dias
                          </span>
                        </span>
                        <span className="text-xs" style={mono}>
                          <span style={{ color: cor(c.resultado_pct) }}>{pct(c.resultado_pct)}</span>
                          <span style={{ color: "var(--text-muted)" }}>{c.indice_pct == null ? " · sem comparação" : ` · ${c.indice} ${pct(c.indice_pct)}`}</span>
                          {c.diferenca != null && <strong className="ml-2 whitespace-nowrap" style={{ color: cor(c.diferenca) }}>{reais(c.diferenca)}</strong>}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <button onClick={() => setTodos(!todos)} className="text-xs underline mt-1" style={{ color: "var(--text-muted)" }}>
                    {todos ? "Ver só os extremos" : `Ver todas (${d.itens.length})`}
                  </button>
                </div>
              </>
            )}
          </section>
        )}

        {dados && (
          <section className="rounded-xl border px-5 py-5 space-y-3" style={cartao}>
            <div>
              <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>O radar</h2>
              <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>
                Cada sugestão contra o Ibovespa, {dados.radar.semanas} semanas depois. As recusadas e as derrubadas também contam.
              </p>
            </div>
            {dados.radar.grupos.every((x) => x.total === 0) ? (
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>O radar ainda não trouxe sugestões.</p>
            ) : (
              <ul>
                {dados.radar.grupos.map((x) => (
                  <li key={x.grupo} className="border-t py-2 flex flex-wrap justify-between gap-x-4 text-sm" style={{ borderColor: "var(--border-soft)" }}>
                    <span>{x.grupo} <span className="text-xs" style={{ color: "var(--text-muted)" }}>({x.total})</span></span>
                    <span className="text-xs" style={mono}>
                      {x.completas === 0 ? <span style={{ color: "var(--text-muted)" }}>nenhuma completou o prazo</span> : (
                        <>{x.venceram} de {x.completas} venceram · <strong style={{ color: cor(x.diferenca_media_pct) }}>{pct(x.diferenca_media_pct)}</strong> em média</>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {dados && (
          <section className="rounded-xl border px-5 py-5 space-y-3" style={cartao}>
            <div>
              <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>Os avisos do app</h2>
              <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>
                Últimos {dados.avisos.dias} dias. Na Sala de Comando, toque em Útil, Mudou minha decisão, Ruído ou Tarde demais.
              </p>
            </div>
            {dados.avisos.avaliados === 0 ? (
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>Você ainda não avaliou nenhum aviso.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-xs" style={{ color: "var(--text-muted)" }}>
                      <th className="py-1.5 pr-4 font-medium text-left">Tipo</th>
                      {["Enviados", "Útil", "Mudou", "Ruído", "Tarde", "Bons"].map((t) => <th key={t} className="py-1.5 pl-3 font-medium text-right">{t}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {dados.avisos.tipos.map((t) => (
                      <tr key={t.categoria} className="border-t" style={{ borderColor: "var(--border-soft)" }}>
                        <td className="py-2 pr-4 whitespace-nowrap">{AVISO[t.categoria] ?? t.categoria}</td>
                        {[t.enviados, t.util, t.mudou, t.ruido, t.tarde].map((n, i) => <td key={i} className="py-2 pl-3 text-right" style={mono}>{n}</td>)}
                        <td className="py-2 pl-3 text-right" style={mono}>{t.pct_bons == null ? "—" : `${t.pct_bons}%`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {dados.avisos.avaliados > 0 && dados.avisos.avaliados < dados.avisos.amostra_minima && (
              <p className="text-xs" style={{ color: "var(--warning)" }}>Poucas avaliações ainda: {dados.avisos.avaliados}. Espere {dados.avisos.amostra_minima} para cortar um tipo de aviso.</p>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
