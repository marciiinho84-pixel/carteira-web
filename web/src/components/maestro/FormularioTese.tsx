"use client";

import React, { useState } from "react";
import { apiFetch } from "@/lib/api";

interface FormularioTeseProps {
  tickerInicial?: string;
  blocoInicial?: string;
  onSuccess?: () => void;
}

const ESTRATEGIAS = [
  { valor: "SWING_TRADE", nome: "Swing trade" },
  { valor: "GROWTH", nome: "Longo prazo: crescimento" },
  { valor: "DEFENSIVOS", nome: "Longo prazo: defensivo" },
  { valor: "FORA_IPS", nome: "Outra" },
];

export default function FormularioTese({ tickerInicial = "", blocoInicial = "", onSuccess }: FormularioTeseProps) {
  const [ticker, setTicker] = useState(tickerInicial);
  const [tese, setTese] = useState("");
  const [invalidacao, setInvalidacao] = useState("");
  const [bloco, setBloco] = useState(ESTRATEGIAS.some((e) => e.valor === blocoInicial) ? blocoInicial : "");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ticker.trim() || !bloco) return;

    setLoading(true);
    setError(null);

    try {
      const payload = {
        ticker: ticker.toUpperCase().trim(),
        bloco_ips: bloco,
        racional: tese.trim(),
        criterio_invalidacao: invalidacao.trim() || null,
      };
      await apiFetch("/teses", { method: "POST", body: JSON.stringify(payload) });
      setSuccess(true);
      setTese("");
      setInvalidacao("");
      onSuccess?.();
      setTimeout(() => setSuccess(false), 3000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao salvar tese");
    } finally {
      setLoading(false);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="rounded-lg border p-4 my-2 space-y-3"
      style={{ borderColor: "var(--border-soft)", background: "var(--bg-app)" }}
    >
      <div className="flex items-center gap-2 mb-1">
        <span className="text-sm font-medium" style={{ color: "var(--text-primary)" }}>Registrar Tese</span>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="block text-xs mb-1" style={{ color: "var(--text-faint)" }}>Ticker *</label>
          <input
            type="text"
            value={ticker}
            onChange={(e) => setTicker(e.target.value.toUpperCase())}
            placeholder="WEGE3"
            className="w-full rounded px-3 py-1.5 text-xs border focus:outline-none"
            style={{ background: "var(--bg-card)", borderColor: "var(--border)", color: "var(--text-body)", fontFamily: "var(--font-plex-mono)" }}
            required
          />
        </div>
        <div>
          <label htmlFor="tese-estrategia" className="block text-xs mb-1" style={{ color: "var(--text-faint)" }}>Estratégia *</label>
          <select
            id="tese-estrategia"
            value={bloco}
            onChange={(e) => setBloco(e.target.value)}
            className="w-full rounded px-3 py-1.5 text-xs border focus:outline-none"
            style={{ background: "var(--bg-card)", borderColor: "var(--border)", color: "var(--text-body)" }}
            required
          >
            <option value="">Escolha…</option>
            {ESTRATEGIAS.map((e) => <option key={e.valor} value={e.valor}>{e.nome}</option>)}
          </select>
        </div>
      </div>
      <p className="text-[11px]" style={{ color: "var(--text-faint)" }}>
        A estratégia define quando o app chama você: queda de 20% e RSI 70 no swing, queda de 50% no longo prazo.
      </p>

      <div>
        <label htmlFor="tese-texto" className="block text-xs mb-1" style={{ color: "var(--text-faint)" }}>Por que você comprou (opcional)</label>
        <textarea
          id="tese-texto"
          value={tese}
          onChange={(e) => setTese(e.target.value)}
          placeholder="Escreva do seu jeito. O Maestro pode propor os critérios depois."
          rows={3}
          className="w-full rounded px-3 py-1.5 text-xs border focus:outline-none resize-none"
          style={{ background: "var(--bg-card)", borderColor: "var(--border)", color: "var(--text-body)" }}
        />
      </div>

      <div>
        <label className="block text-xs mb-1" style={{ color: "var(--text-faint)" }}>O que faria você sair (opcional)</label>
        <textarea
          value={invalidacao}
          onChange={(e) => setInvalidacao(e.target.value)}
          placeholder="Quando você sairia? Qual evento invalidaria a tese?"
          rows={2}
          className="w-full rounded px-3 py-1.5 text-xs border focus:outline-none resize-none"
          style={{ background: "var(--bg-card)", borderColor: "var(--border)", color: "var(--text-body)" }}
        />
      </div>

      {error && (
        <p className="text-xs rounded p-2" style={{ color: "var(--negative)", background: "rgba(180,68,44,0.08)" }}>{error}</p>
      )}
      {success && (
        <p className="text-xs rounded p-2" style={{ color: "var(--positive)", background: "rgba(74,124,89,0.08)" }}>
          Tese registrada com sucesso!
        </p>
      )}

      <button
        type="submit"
        disabled={loading || !ticker.trim() || !bloco}
        className="w-full py-2 rounded text-xs font-semibold transition-all disabled:opacity-50"
        style={{
          background: "var(--accent)",
          color: "var(--bg-card)",
        }}
      >
        {loading ? "Salvando..." : "Registrar Tese"}
      </button>
    </form>
  );
}
