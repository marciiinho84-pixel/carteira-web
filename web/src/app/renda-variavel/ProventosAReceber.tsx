"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/lib/api";
import { mascarar, useValoresOcultos } from "@/lib/valores";

interface Provento {
  id: number;
  ativo: string;
  tipo: string;
  qtd: number;
  data_com: string;
  data_pagamento: string | null;
  valor: number;
  quando: string;
  situacao: "previsto" | "confirmar" | "sem_data";
}

interface AReceber {
  itens: Provento[];
  total_previsto: number;
  total_30d: number;
  total_a_confirmar: number;
}

const mono = { fontFamily: "var(--font-plex-mono)" };
const TIPO: Record<string, string> = { DIVIDENDO: "Dividendo", JCP: "JCP", RENDIMENTO: "Rendimento" };

function brl(n: number): string {
  return mascarar("R$ " + n.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
}
function dataBr(iso: string): string {
  const [a, m, d] = iso.split("-");
  return `${d}/${m}/${a}`;
}
/** "1.234,56" ou "1234.56" → 1234.56 */
function lerValor(txt: string): number {
  const t = txt.trim();
  return Number(t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t);
}

export default function ProventosAReceber({ refreshKey, onLancado }: { refreshKey: number; onLancado: () => void }) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [dados, setDados] = useState<AReceber | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [editando, setEditando] = useState<number | null>(null);
  const [valor, setValor] = useState("");
  const [salvando, setSalvando] = useState(false);

  const carregar = useCallback(
    () => apiFetch<AReceber>("/proventos/a-receber")
      .then((d) => { setDados(d); setErro(null); })
      .catch((e: unknown) => setErro(e instanceof Error ? e.message : "Erro ao carregar proventos")),
    [],
  );
  useEffect(() => { void carregar(); }, [carregar, refreshKey]);

  async function confirmar(p: Provento) {
    const v = lerValor(valor);
    if (!(v > 0)) { setErro("Informe o valor que caiu na conta."); return; }
    setSalvando(true);
    try {
      await apiFetch(`/proventos/${p.id}/confirmar`, { method: "POST", body: JSON.stringify({ valor: v }) });
      setEditando(null);
      await carregar();
      onLancado();
    } catch (e: unknown) {
      setErro(e instanceof Error ? e.message : "Erro ao lançar");
    } finally {
      setSalvando(false);
    }
  }

  return (
    <section
      className="rounded-xl border px-5 py-4"
      style={{ borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" }}
    >
      <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>Proventos a receber</h2>
      <p className="text-sm mb-3" style={{ color: "var(--text-muted)" }}>
        Valor líquido previsto. Só entra no caixa quando você confirmar que caiu na conta.
      </p>
      {erro && <p className="text-sm mb-2" style={{ color: "var(--negative)" }}>{erro}</p>}
      {dados && dados.itens.length === 0 && (
        <p className="text-sm italic" style={{ color: "var(--text-faint)" }}>Nenhum provento anunciado para as suas posições.</p>
      )}
      {dados && dados.itens.length > 0 && (
        <>
          <div className="flex flex-wrap gap-6 mb-3 text-sm" style={{ color: "var(--text-muted)" }}>
            <span>Próximos 30 dias <strong style={{ ...mono, color: "var(--positive)" }}>{brl(dados.total_30d)}</strong></span>
            <span>Total previsto <strong style={{ ...mono, color: "var(--positive)" }}>{brl(dados.total_previsto)}</strong></span>
            {dados.total_a_confirmar > 0 && (
              <span>A confirmar <strong style={{ ...mono, color: "var(--warning)" }}>{brl(dados.total_a_confirmar)}</strong></span>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-y text-xs uppercase" style={{ borderColor: "var(--border-soft)", color: "var(--text-faint)" }}>
                  <th className="px-3 py-2 text-left">Crédito</th>
                  <th className="px-3 py-2 text-left">Ativo</th>
                  <th className="px-3 py-2 text-left">Tipo</th>
                  <th className="px-3 py-2 text-right">Qtd na data-com</th>
                  <th className="px-3 py-2 text-right">Valor líquido</th>
                  <th className="px-3 py-2 text-right" />
                </tr>
              </thead>
              <tbody>
                {dados.itens.map((p) => (
                  <tr key={p.id} className="border-b" style={{ borderColor: "var(--border-soft)" }}>
                    <td className="px-3 py-2">
                      <span className="font-bold" style={{ color: p.situacao === "confirmar" ? "var(--warning)" : "var(--text-primary)" }}>
                        {p.situacao === "confirmar" ? `previsto ${p.quando}` : p.quando}
                      </span>
                      {p.data_pagamento && (
                        <span className="ml-2" style={{ ...mono, color: "var(--text-muted)" }}>{dataBr(p.data_pagamento)}</span>
                      )}
                    </td>
                    <td className="px-3 py-2 font-bold">
                      <Link href={`/ativos/${p.ativo}`} className="hover:underline" style={{ color: "var(--purple-accent)" }}>{p.ativo}</Link>
                    </td>
                    <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>{TIPO[p.tipo] ?? p.tipo}</td>
                    <td className="px-3 py-2 text-right" style={{ ...mono, color: "var(--text-muted)" }} title={`Data-com: ${dataBr(p.data_com)}`}>
                      {p.qtd.toLocaleString("pt-BR")}
                    </td>
                    <td className="px-3 py-2 text-right font-bold" style={{ ...mono, color: "var(--positive)" }}>
                      {brl(p.valor)}
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {editando === p.id ? (
                        <span className="inline-flex items-center gap-2">
                          <input
                            autoFocus
                            aria-label={`Valor creditado de ${p.ativo}`}
                            inputMode="decimal"
                            value={valor}
                            onChange={(e) => setValor(e.target.value)}
                            onKeyDown={(e) => { if (e.key === "Enter" && !salvando) void confirmar(p); if (e.key === "Escape") setEditando(null); }}
                            className="rounded border px-2 py-1 w-24 text-right"
                            style={{ ...mono, background: "var(--bg-app)", borderColor: "var(--border)", color: "var(--text-body)" }}
                          />
                          <button disabled={salvando} onClick={() => void confirmar(p)} className="font-bold hover:underline disabled:opacity-50" style={{ color: "var(--positive)" }}>
                            {salvando ? "Lançando…" : "Lançar"}
                          </button>
                          <button onClick={() => setEditando(null)} className="hover:underline" style={{ color: "var(--text-faint)" }}>cancelar</button>
                        </span>
                      ) : p.situacao === "confirmar" || p.quando === "hoje" ? (
                        <button
                          onClick={() => { setEditando(p.id); setValor(p.valor.toFixed(2).replace(".", ",")); setErro(null); }}
                          className="hover:underline font-bold"
                          style={{ color: "var(--purple-accent)" }}
                        >
                          Caiu na conta
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
