"use client";

import { alternarValores, useValoresOcultos } from "@/lib/valores";

/** Olho aberto: valores à mostra. Olho fechado: valores escondidos. */
export default function BotaoValores({ comTexto = false }: { comTexto?: boolean }) {
  const ocultos = useValoresOcultos();
  const acao = ocultos ? "Mostrar valores" : "Esconder valores";
  return (
    <button
      type="button"
      onClick={alternarValores}
      aria-label={acao}
      title={acao}
      className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition"
      style={{ color: ocultos ? "var(--accent-strong)" : "var(--text-muted)", background: ocultos ? "rgba(193,95,60,0.12)" : "transparent" }}
    >
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" className="shrink-0" aria-hidden>
        {ocultos ? (
          <>
            <path d="M1.5 6.5c1.4 2.4 3.7 3.7 6.5 3.7s5.1-1.3 6.5-3.7" />
            <path d="M8 10.2v2.3M4.4 9.3l-1.1 2M11.6 9.3l1.1 2" />
          </>
        ) : (
          <>
            <path d="M1.5 8C2.9 5.3 5.2 3.9 8 3.9S13.1 5.3 14.5 8C13.1 10.7 10.8 12.1 8 12.1S2.9 10.7 1.5 8Z" />
            <circle cx="8" cy="8" r="2" />
          </>
        )}
      </svg>
      {comTexto && <span className="truncate whitespace-nowrap">{acao}</span>}
    </button>
  );
}
