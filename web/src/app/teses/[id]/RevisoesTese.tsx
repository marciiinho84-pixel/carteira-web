"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import RevisaoConteudo, { type Revisao } from "@/components/teses/RevisaoConteudo";

export default function RevisoesTese({ teseId }: { teseId: number }) {
  const [itens, setItens] = useState<Revisao[]>([]);

  useEffect(() => {
    apiFetch<Revisao[]>(`/teses/${teseId}/revisoes`).then(setItens).catch(() => setItens([])); // histórico: a tela vive sem ele
  }, [teseId]);

  if (itens.length === 0) return null;
  return (
    <section
      className="rounded-xl border px-5 py-5 space-y-2"
      style={{ borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" }}
    >
      <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>Revisões depois de cada balanço</h2>
      {itens.map((r) => (
        <details key={r.rotulo} className="border-t pt-2" style={{ borderColor: "var(--border-soft)" }}>
          <summary className="cursor-pointer text-sm"><strong>{r.rotulo}</strong> · {r.frase}</summary>
          <div className="mt-3"><RevisaoConteudo r={r} /></div>
        </details>
      ))}
    </section>
  );
}
