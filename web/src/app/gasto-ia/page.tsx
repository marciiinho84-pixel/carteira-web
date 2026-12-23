"use client";

export const dynamic = "force-dynamic";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Nav from "@/components/Nav";
import { clearToken, gastoIA, nomeMes, reais, COR_SITUACAO_GASTO, type GastoIA } from "@/lib/api";
import { useValoresOcultos } from "@/lib/valores";

const card = {
  borderColor: "var(--border)",
  background: "var(--bg-card)",
  boxShadow: "0 1px 3px rgba(61,54,41,0.06)",
};

const SITUACAO = {
  OK: "Dentro do teto",
  ATENCAO: "Perto do teto",
  ACIMA: "Acima do teto: análises automáticas paradas até o mês que vem",
};

export default function GastoIAPage() {
  useValoresOcultos(); // redesenha quando o olho muda
  const router = useRouter();
  const [dados, setDados] = useState<GastoIA | null>(null);
  const [erro, setErro] = useState<string | null>(null);

  const carregar = useCallback(() => {
    gastoIA()
      .then((d) => {
        setDados(d);
        setErro(null);
      })
      .catch((e: Error) => {
        if (/401|token|autentic/i.test(e.message)) {
          clearToken();
          router.push("/login");
        } else setErro(e.message);
      });
  }, [router]);

  useEffect(() => {
    carregar();
    // voltar para a aba depois de conversar com o Maestro já mostra o valor novo
    window.addEventListener("focus", carregar);
    return () => window.removeEventListener("focus", carregar);
  }, [carregar]);

  const cor = dados ? COR_SITUACAO_GASTO[dados.situacao] : "var(--text-muted)";

  return (
    <div className="flex min-h-screen" style={{ background: "var(--bg-app)", color: "var(--text-body)" }}>
      <Nav />
      <main className="flex-1 min-w-0 p-4 md:p-6 space-y-4 max-w-3xl">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <h1 className="text-xl font-bold" style={{ color: "var(--text-primary)", fontFamily: "var(--font-source-serif)" }}>
            Gasto com IA
          </h1>
          <button
            onClick={carregar}
            className="rounded-lg px-3 py-2 text-sm border"
            style={{ borderColor: "var(--border)", color: "var(--text-body)" }}
          >
            ↻ Atualizar
          </button>
        </div>

        {erro && (
          <p role="alert" className="text-sm" style={{ color: "var(--negative)" }}>
            Não consegui ler o gasto: {erro}
          </p>
        )}
        {!dados && !erro && <p className="text-sm" style={{ color: "var(--text-faint)" }}>Carregando…</p>}

        {dados && (
          <>
            <section className="rounded-xl border p-5" style={card}>
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>{nomeMes(dados.mes_atual)}</p>
              <p className="mt-1 text-3xl font-bold" style={{ color: "var(--text-primary)" }}>{reais(dados.total_mes)}</p>
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>
                de {reais(dados.teto)} ({dados.pct_teto.toLocaleString("pt-BR")}%)
              </p>
              <div
                role="progressbar"
                aria-label="Parte do teto já gasta"
                aria-valuenow={Math.min(dados.pct_teto, 100)}
                aria-valuemin={0}
                aria-valuemax={100}
                className="mt-3 h-2 rounded-full overflow-hidden"
                style={{ background: "var(--bg-card-alt)" }}
              >
                <div className="h-full" style={{ width: `${Math.min(dados.pct_teto, 100)}%`, background: cor }} />
              </div>
              <p className="mt-2 text-xs font-semibold" style={{ color: cor }}>{SITUACAO[dados.situacao]}</p>
            </section>

            <section className="rounded-xl border p-5" style={card}>
              <h2 className="text-sm font-bold" style={{ color: "var(--text-primary)" }}>Mês a mês</h2>
              <ul className="mt-2">
                {dados.meses.map((m) => (
                  <li key={m.mes} className="py-3 border-t first:border-t-0" style={{ borderColor: "var(--border)" }}>
                    <div className="flex justify-between gap-3 text-sm font-semibold">
                      <span>{nomeMes(m.mes)}</span>
                      <span>{reais(m.total)}</span>
                    </div>
                    {m.origens.length === 0 && (
                      <p className="text-xs mt-1" style={{ color: "var(--text-faint)" }}>Nenhum uso registrado.</p>
                    )}
                    {m.origens.map((o) => (
                      <div key={o.nome} className="flex justify-between gap-3 text-xs mt-1" style={{ color: "var(--text-muted)" }}>
                        <span>{o.nome}</span>
                        <span>{reais(o.total)}</span>
                      </div>
                    ))}
                  </li>
                ))}
              </ul>
            </section>

            <p className="text-xs" style={{ color: "var(--text-faint)" }}>
              {dados.desde
                ? `Medido desde ${new Date(dados.desde).toLocaleDateString("pt-BR")}; o uso anterior não foi registrado. `
                : "A medição começa no próximo uso da IA; o uso anterior não foi registrado. "}
              Valor calculado pelo app, convertido pelo dólar oficial, sem IOF nem tarifa do cartão. A fatura da Anthropic
              pode vir um pouco maior.
            </p>
          </>
        )}
      </main>
    </div>
  );
}
