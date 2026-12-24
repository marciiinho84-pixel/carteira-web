"use client";

import { useState } from "react";
import Link from "next/link";
import RespostaTese from "@/app/teses/[id]/RespostaTese";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";
import RevisaoConteudo, { type Revisao } from "./RevisaoConteudo";

/** Quadro da Sala de Comando: some quando não há revisão esperando. */
export default function RevisoesPendentes({ iniciais }: { iniciais: Revisao[] }) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [aberta, setAberta] = useState<number | null>(null);
  const [respondidas, setRespondidas] = useState<number[]>([]);
  const lista = iniciais.filter((r) => !respondidas.includes(r.tese_id));

  if (lista.length === 0) return null;
  return (
    <section
      className="rounded-xl border"
      style={{ borderColor: "var(--accent)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" }}
    >
      <div className="px-5 py-3 border-b" style={{ borderColor: "var(--border-soft)" }}>
        <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>Revisão das teses</h2>
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          {lista.length === 1 ? "1 tese espera" : `${lista.length} teses esperam`} sua resposta depois do balanço
        </p>
      </div>
      <ul>
        {lista.map((r) => {
          const ver = aberta === r.tese_id;
          return (
            <li key={r.tese_id} className="border-b last:border-b-0" style={{ borderColor: "var(--border-soft)" }}>
              <button
                onClick={() => setAberta(ver ? null : r.tese_id)}
                aria-expanded={ver}
                className="w-full text-left px-5 py-3 flex items-start justify-between gap-3"
              >
                <span className="min-w-0">
                  <strong style={{ fontFamily: "var(--font-plex-mono)", color: "var(--text-primary)" }}>{r.ticker}</strong>{" "}
                  <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                    {r.rotulo}
                    {r.resultado_posicao != null
                      ? ` · sua posição ${r.resultado_posicao > 0 ? "+" : ""}${String(r.resultado_posicao).replace(".", ",")}%`
                      : " · sem posição"}
                  </span>
                  <span className="block text-sm" style={{ color: "var(--text-body)" }}>{textoSemReais(r.frase)}</span>
                </span>
                <span className="text-xs shrink-0 pt-1" style={{ color: "var(--accent-strong)" }}>{ver ? "Fechar" : "Revisar"}</span>
              </button>
              {ver && (
                <div className="px-5 pb-5 space-y-4">
                  <RevisaoConteudo r={r} />
                  <RespostaTese
                    teseId={r.tese_id}
                    ativa
                    onEncerrada={() => {}}
                    onRespondida={() => { setRespondidas((x) => [...x, r.tese_id]); setAberta(null); }}
                  />
                  <Link href={`/teses/${r.tese_id}`} className="text-xs underline" style={{ color: "var(--text-muted)" }}>Abrir a tela da tese</Link>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
