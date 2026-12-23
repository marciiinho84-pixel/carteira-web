"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Nav from "@/components/Nav";
import { apiFetch, clearToken } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

interface Leitura { resumo: string; observar: string; trechos: { trecho: string; por_que: string }[] }
interface Sugestao {
  id: number; ticker: string; nome: string; setor: string | null;
  estado: "SUGERIDA" | "ACEITA" | "RECUSADA" | "DERRUBADA";
  sinais: string; resumo: string; criado_em: string; motivo_recusa: string | null; url: string | null;
  leu_resultado: boolean; bdr: boolean; defesa: Leitura | null; ataque: Leitura | null;
  retorno_pct: number | null; indice_pct: number | null; diferenca_pct: number | null;
}

const ESTADO: Record<Sugestao["estado"], { nome: string; cor: string }> = {
  SUGERIDA: { nome: "Espera sua resposta", cor: "var(--accent-strong)" },
  ACEITA: { nome: "Na watchlist", cor: "var(--positive)" },
  RECUSADA: { nome: "Você recusou", cor: "var(--text-muted)" },
  DERRUBADA: { nome: "Derrubada na contestação", cor: "var(--text-muted)" },
};
const cartao = { borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" };
const pct = (n: number) => `${n > 0 ? "+" : ""}${n.toFixed(1).replace(".", ",")}%`;

function Lado({ titulo, l }: { titulo: string; l: Leitura }) {
  return (
    <div className="space-y-1">
      <h3 className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>{titulo}</h3>
      <p className="text-sm">{textoSemReais(l.resumo)}</p>
      <details>
        <summary className="text-xs cursor-pointer" style={{ color: "var(--text-muted)" }}>Trechos conferidos</summary>
        <div className="mt-1 space-y-1 text-xs">
          {l.trechos.map((t, i) => (
            <blockquote key={i} className="border-l-2 pl-2" style={{ borderColor: "var(--border)" }}>
              “{textoSemReais(t.trecho)}” <span style={{ color: "var(--text-muted)" }}>{textoSemReais(t.por_que)}</span>
            </blockquote>
          ))}
          <p><strong>O que observar:</strong> {textoSemReais(l.observar)}</p>
        </div>
      </details>
    </div>
  );
}

export default function PaginaRadar() {
  useValoresOcultos(); // redesenha quando o olho muda
  const router = useRouter();
  const [itens, setItens] = useState<Sugestao[] | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [recusando, setRecusando] = useState<number | null>(null);
  const [motivo, setMotivo] = useState("");
  const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem("carteira_token")) { router.replace("/login"); return; }
    apiFetch<Sugestao[]>("/radar").then(setItens).catch((e: Error) => {
      if (e.message.includes("401")) { clearToken(); router.replace("/login"); return; }
      setErro(e.message);
    });
  }, [router]);

  async function responder(id: number, aceita: boolean) {
    setOcupado(true);
    setErro(null);
    try {
      const novo = await apiFetch<Sugestao>(`/radar/${id}/responder`, { method: "POST", body: JSON.stringify({ aceita, motivo }) });
      setItens((xs) => xs?.map((x) => (x.id === id ? novo : x)) ?? null);
      setRecusando(null);
      setMotivo("");
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Não consegui gravar a resposta.");
    } finally {
      setOcupado(false);
    }
  }

  const abertas = itens?.filter((s) => s.estado === "SUGERIDA") ?? [];
  const outras = itens?.filter((s) => s.estado !== "SUGERIDA") ?? [];

  return (
    <div className="flex min-h-screen" style={{ background: "var(--bg-app)", color: "var(--text-body)" }}>
      <Nav />
      <main className="flex-1 min-w-0 px-4 py-6 md:px-8 space-y-5">
        <div>
          <h1 className="text-2xl font-semibold" style={{ color: "var(--text-primary)", fontFamily: "var(--font-source-serif)" }}>Radar</h1>
          <p className="text-sm mt-1 max-w-2xl" style={{ color: "var(--text-muted)" }}>
            Até 3 empresas por semana que você não tem, com liquidez e dívida sob controle. Cada uma passou por uma defesa e um
            ataque. É convite para estudar, não recomendação de compra.
          </p>
        </div>
        {erro && <p role="alert" className="text-sm" style={{ color: "var(--negative)" }}>{erro}</p>}
        {!itens && !erro && <div className="animate-pulse h-48 rounded-xl" style={{ background: "var(--bg-card)" }} />}
        {itens && abertas.length === 0 && (
          <p className="text-sm">Nada esperando sua resposta. O radar roda aos domingos, às 11h.</p>
        )}

        {abertas.map((s) => (
          <article key={s.id} className="rounded-xl border px-5 py-5 space-y-3" style={cartao}>
            <header>
              <h2 className="text-lg font-semibold" style={{ color: "var(--text-primary)" }}>
                <Link href={`/ativos/${s.ticker}`} className="hover:underline" style={{ fontFamily: "var(--font-plex-mono)" }}>{s.ticker}</Link>{" "}
                <span className="text-sm font-normal" style={{ color: "var(--text-muted)" }}>{s.nome}{s.setor && ` · ${s.setor}`}</span>
              </h2>
              <p className="text-sm mt-1">{textoSemReais(s.sinais)}</p>
            </header>
            <div className="grid md:grid-cols-2 gap-4">
              {s.defesa && <Lado titulo="Por que olhar" l={s.defesa} />}
              {s.ataque && <Lado titulo="O que pesa contra" l={s.ataque} />}
            </div>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>
              {s.url ? <a href={s.url} target="_blank" rel="noreferrer" className="underline">Abrir o resultado oficial</a>
                : s.bdr ? "BDR: números do Yahoo, sem o balanço oficial." : "O resultado oficial não foi lido."}
            </p>
            {recusando === s.id ? (
              <div className="space-y-2">
                <label className="block text-xs" style={{ color: "var(--text-muted)" }}>
                  Por que não? (opcional)
                  <input value={motivo} onChange={(e) => setMotivo(e.target.value)} autoFocus
                    className="block mt-1 w-full max-w-md rounded-lg border px-3 py-2 text-sm"
                    style={{ background: "var(--bg-app)", borderColor: "var(--border)", color: "var(--text-body)" }} />
                </label>
                <div className="flex gap-2">
                  <button disabled={ocupado} onClick={() => responder(s.id, false)} className="rounded-lg border px-4 py-2 text-sm font-semibold disabled:opacity-50" style={{ borderColor: "var(--border)" }}>Confirmar recusa</button>
                  <button onClick={() => { setRecusando(null); setMotivo(""); }} className="px-3 py-2 text-sm" style={{ color: "var(--text-muted)" }}>Voltar</button>
                </div>
              </div>
            ) : (
              <div className="flex flex-wrap gap-2">
                <button disabled={ocupado} onClick={() => responder(s.id, true)} className="rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-50"
                  style={{ background: "var(--accent)", color: "var(--bg-card)" }}>Incluir na watchlist</button>
                <button disabled={ocupado} onClick={() => setRecusando(s.id)} className="rounded-lg border px-4 py-2 text-sm font-semibold disabled:opacity-50"
                  style={{ borderColor: "var(--border)" }}>Não me interessa</button>
              </div>
            )}
          </article>
        ))}

        {outras.length > 0 && (
          <section className="rounded-xl border px-5 py-4" style={cartao}>
            <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>Anteriores</h2>
            <ul className="mt-1">
              {outras.map((s) => (
                <li key={s.id} className="border-t py-2 text-sm" style={{ borderColor: "var(--border-soft)" }}>
                  <div className="flex flex-wrap justify-between gap-x-4">
                    <span>
                      <strong style={{ fontFamily: "var(--font-plex-mono)" }}>{s.ticker}</strong>{" "}
                      <span className="text-xs" style={{ color: ESTADO[s.estado].cor }}>{ESTADO[s.estado].nome}</span>{" "}
                      <span className="text-xs" style={{ color: "var(--text-muted)" }}>{new Date(s.criado_em).toLocaleDateString("pt-BR")}</span>
                    </span>
                    {s.retorno_pct != null && s.indice_pct != null && (
                      <span className="text-xs" style={{ fontFamily: "var(--font-plex-mono)" }}>{pct(s.retorno_pct)} · Ibovespa {pct(s.indice_pct)}</span>
                    )}
                  </div>
                  <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>{textoSemReais(s.motivo_recusa ?? s.resumo)}</p>
                </li>
              ))}
            </ul>
          </section>
        )}
      </main>
    </div>
  );
}
