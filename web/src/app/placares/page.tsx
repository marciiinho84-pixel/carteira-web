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
  resultado_comparavel: number | null; indice_comparavel: number | null;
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

const nBloco = (b: string) => BLOCO[b] ?? b;
const comSinal = (n: number) => `${n > 0 ? "+" : ""}${reais(n)}`;
const contra = (n: number) => (n >= 0 ? "a mais" : "a menos");

function Titulo({ children, nota }: { children: string; nota?: string }) {
  return (
    <div>
      <h3 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>{children}</h3>
      {nota && <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>{nota}</p>}
    </div>
  );
}

function Linha({ nome, detalhe, valor, tom, forte }: { nome: string; detalhe?: string; valor: string; tom?: string; forte?: boolean }) {
  return (
    <li className="border-t py-2 flex items-baseline justify-between gap-4 text-sm" style={{ borderColor: "var(--border-soft)" }}>
      <span className={forte ? "font-semibold" : ""}>
        {nome}{detalhe && <span className="block text-xs font-normal" style={{ color: "var(--text-muted)" }}>{detalhe}</span>}
      </span>
      <span className={`whitespace-nowrap ${forte ? "font-semibold" : ""}`} style={{ ...mono, color: tom ?? "var(--text-primary)" }}>{valor}</span>
    </li>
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
  const indices = [...new Set((d?.itens ?? []).map((c) => `${nBloco(c.bloco)} com ${c.indice}`))].sort();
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
            <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>Suas decisões</h2>
            {!d || !g || g.total === 0 ? (
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>Ainda não há decisões para medir. Se a carteira está vazia, clique em Recalcular.</p>
            ) : (
              <>
                {g.diferenca_total != null && g.resultado_comparavel != null && g.indice_comparavel != null && (
                  <div>
                    <p className="text-sm" style={{ color: "var(--text-muted)" }}>Escolher os ativos rendeu mais do que investir no índice?</p>
                    <p className="text-xl font-semibold mt-1" style={{ color: "var(--text-primary)", fontFamily: "var(--font-source-serif)" }}>
                      {g.diferenca_total >= 0 ? "Sim, até aqui: " : "Não, até aqui: "}
                      <span style={{ color: cor(g.diferenca_total) }}>{reais(Math.abs(g.diferenca_total))} {contra(g.diferenca_total)}</span>.
                    </p>
                    <ul className="mt-3 max-w-xl">
                      <Linha nome="Resultado das suas decisões" valor={comSinal(g.resultado_comparavel)} />
                      <Linha nome="Se o mesmo dinheiro estivesse no índice" valor={comSinal(g.indice_comparavel)} />
                      <Linha nome="Diferença" valor={comSinal(g.diferenca_total)} tom={cor(g.diferenca_total)} forte />
                    </ul>
                    <p className="text-xs mt-2 max-w-xl" style={{ color: "var(--text-muted)" }}>
                      Uma decisão é um ativo, da primeira compra até vender tudo, ou até hoje. A conta simula pôr o mesmo dinheiro,
                      nos mesmos dias, no índice do bloco: {indices.join("; ")}. Proventos entram; renda fixa e FUNCEF, não.
                      {g.total > g.comparaveis && ` De ${g.total} decisões, ${g.total - g.comparaveis} ficaram fora por falta da data de compra ou do índice no dia.`}
                    </p>
                  </div>
                )}
                {g.comparaveis > 0 && (
                  <div className="max-w-xl">
                    <Titulo nota="Não é o mesmo que dar lucro: se o ativo cai 5% e o índice cai 10%, a decisão foi melhor que o índice.">Quantas decisões renderam mais que o índice</Titulo>
                    <ul className="mt-1">
                      {([["Já vendidas", d.encerradas], ["Ainda na carteira", d.abertas], ["Total", g]] as const).filter(([, r]) => r.comparaveis > 0).map(([nome, r]) => (
                        <Linha key={nome} nome={nome} forte={nome === "Total"} valor={`${r.venceram_indice} de ${r.comparaveis}`}
                          detalhe={r.diferenca_total == null || nome === "Total" ? undefined : `${reais(Math.abs(r.diferenca_total))} ${contra(r.diferenca_total)} que o índice`} />
                      ))}
                    </ul>
                  </div>
                )}
                <div className="max-w-xl">
                  <Titulo nota={`Aqui o índice não entra: é só ganhar ou perder dinheiro, nas ${g.total} decisões.`}>Quantas deram lucro</Titulo>
                  <ul className="mt-1">
                    <Linha nome={`${g.com_ganho} com lucro`} detalhe={g.dias_ganho == null ? undefined : `${g.dias_ganho} dias com o ativo, em média`} valor={g.ganho_medio_pct == null ? "—" : `${pct(g.ganho_medio_pct)} em média`} tom={cor(g.ganho_medio_pct)} />
                    <Linha nome={`${g.com_perda} com prejuízo`} detalhe={g.dias_perda == null ? undefined : `${g.dias_perda} dias com o ativo, em média`} valor={g.perda_media_pct == null ? "—" : `${pct(g.perda_media_pct)} em média`} tom={cor(g.perda_media_pct)} />
                  </ul>
                </div>
                {g.comparaveis < d.amostra_minima && (
                  <p className="text-xs" style={{ color: "var(--warning)" }}>
                    Só {g.comparaveis} decisões puderam ser comparadas. Com menos de {d.amostra_minima}, o resultado pode ser sorte ou azar.
                  </p>
                )}
                <div className="max-w-xl">
                  <Titulo nota="A diferença em dinheiro para o índice de cada bloco.">Por bloco</Titulo>
                  <ul className="mt-1">
                    {d.blocos.map((b) => (
                      <Linha key={b.bloco} nome={nBloco(b.bloco)} valor={b.diferenca_total == null ? "sem comparação" : comSinal(b.diferenca_total)} tom={cor(b.diferenca_total)}
                        detalhe={[
                          b.comparaveis > 0 && `${b.venceram_indice} de ${b.comparaveis} renderam mais que ${d.itens.find((c) => c.bloco === b.bloco)?.indice ?? "o índice"}`,
                          b.ganho_medio_pct != null && `lucro médio ${pct(b.ganho_medio_pct)}`,
                          b.perda_media_pct != null && `prejuízo médio ${pct(b.perda_media_pct)}`,
                        ].filter(Boolean).join(" · ")} />
                    ))}
                  </ul>
                </div>
                <div>
                  <Titulo nota="Quanto o ativo rendeu, quanto o índice rendeu no mesmo período e a diferença em dinheiro.">
                    {todos ? "Todas as decisões" : "As que mais ajudaram e as que mais custaram"}
                  </Titulo>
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
                          <span style={{ color: cor(c.resultado_pct) }}>rendeu {pct(c.resultado_pct)}</span>
                          <span style={{ color: "var(--text-muted)" }}> · <span className="whitespace-nowrap">{c.indice_pct == null ? "sem comparação" : `${c.indice} ${pct(c.indice_pct)}`}</span></span>
                          {c.diferenca != null && <strong className="ml-2 whitespace-nowrap" style={{ color: cor(c.diferenca) }}>{comSinal(c.diferenca)}</strong>}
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
                Teria valido a pena seguir as sugestões? Cada uma é comparada com o Ibovespa {dados.radar.semanas} semanas depois, até as que você recusou e as que a contestação derrubou.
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
                        <>{x.venceram} de {x.completas} renderam mais que o Ibovespa · <strong style={{ color: cor(x.diferenca_media_pct) }}>{pct(x.diferenca_media_pct)}</strong> de diferença média</>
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
                Quais tipos de aviso valem a pena manter? Conta o que você respondeu na Sala de Comando nos últimos {dados.avisos.dias} dias. Aproveitados são os marcados como Útil ou Mudou minha decisão.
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
                      {["Aproveitados", "Enviados", "Útil", "Mudou", "Ruído", "Tarde"].map((t) => <th key={t} className="py-1.5 pl-3 font-medium text-right">{t}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {dados.avisos.tipos.map((t) => (
                      <tr key={t.categoria} className="border-t" style={{ borderColor: "var(--border-soft)" }}>
                        <td className="py-2 pr-4 whitespace-nowrap">{AVISO[t.categoria] ?? t.categoria}</td>
                        <td className="py-2 pl-3 text-right font-semibold" style={mono}>{t.pct_bons == null ? "—" : `${t.pct_bons}%`}</td>
                        {[t.enviados, t.util, t.mudou, t.ruido, t.tarde].map((n, i) => <td key={i} className="py-2 pl-3 text-right" style={mono}>{n}</td>)}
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
