"use client";

import { useEffect, useRef, useState } from "react";
import { apiFetch, reais } from "@/lib/api";
import { useValoresOcultos } from "@/lib/valores";

interface Modelo {
  id: string;
  nome: string;
  provedor: string;
  descricao: string;
  disponivel: boolean;
  custo_estimado: number;
}
interface Lista { atual: string; modelos: Modelo[] }

/** Troca o modelo do Maestro. A escolha fica no servidor e vale em todos os aparelhos. */
export default function SeletorModelo({ bloqueado }: { bloqueado: boolean }) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [lista, setLista] = useState<Lista | null>(null);
  const [aberto, setAberto] = useState(false);
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const caixa = useRef<HTMLDivElement>(null);

  useEffect(() => {
    apiFetch<Lista>("/maestro/modelos").then(setLista).catch(() => setLista(null));
  }, []);

  useEffect(() => {
    if (!aberto) return;
    const fora = (e: MouseEvent) => { if (!caixa.current?.contains(e.target as Node)) setAberto(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setAberto(false); };
    document.addEventListener("mousedown", fora);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", fora); document.removeEventListener("keydown", esc); };
  }, [aberto]);

  async function escolher(id: string) {
    setSalvando(true);
    setErro(null);
    try {
      setLista(await apiFetch<Lista>("/maestro/modelo", { method: "PUT", body: JSON.stringify({ modelo: id }) }));
      setAberto(false);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Não consegui trocar o modelo.");
    } finally {
      setSalvando(false);
    }
  }

  if (!lista) return null;
  const atual = lista.modelos.find((m) => m.id === lista.atual);
  const provedores = [...new Set(lista.modelos.map((m) => m.provedor))];

  return (
    <div ref={caixa} className="relative min-w-0">
      <button
        onClick={() => setAberto(!aberto)}
        disabled={bloqueado}
        aria-expanded={aberto}
        aria-label={`Modelo: ${atual?.nome}. Trocar`}
        className="flex items-center gap-1 max-w-full rounded-lg border px-2.5 py-1 text-xs font-semibold disabled:opacity-50"
        style={{ borderColor: "var(--border)", background: "var(--bg-card)", color: "var(--text-body)" }}
      >
        <span className="truncate">{atual?.nome}</span>
        <span aria-hidden>▾</span>
      </button>

      {aberto && (
        <div
          className="fixed left-3 right-3 top-14 sm:absolute sm:left-0 sm:right-auto sm:top-full sm:mt-1 sm:w-80 z-50 rounded-xl border p-2 overflow-y-auto"
          style={{ borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 8px 24px rgba(61,54,41,0.18)", maxHeight: "75vh" }}
        >
          {provedores.map((p) => {
            const itens = lista.modelos.filter((m) => m.provedor === p);
            return (
              <div key={p} className="pb-1">
                <p className="px-2 pt-1 pb-0.5 text-[11px] font-semibold" style={{ color: "var(--text-faint)" }}>{p}</p>
                {!itens.some((m) => m.disponivel) && (
                  <p className="px-2 pb-1 text-xs" style={{ color: "var(--warning)" }}>
                    Falta cadastrar a chave de acesso no servidor.
                  </p>
                )}
                {itens.map((m) => {
                  const ativo = m.id === lista.atual;
                  return (
                    <button
                      key={m.id}
                      disabled={!m.disponivel || salvando}
                      onClick={() => void escolher(m.id)}
                      aria-pressed={ativo}
                      className="block w-full text-left rounded-lg px-2 py-1.5 disabled:opacity-50"
                      style={{ background: ativo ? "rgba(193,95,60,0.12)" : "transparent" }}
                    >
                      <span className="flex justify-between gap-2 text-sm font-medium" style={{ color: ativo ? "var(--accent-strong)" : "var(--text-body)" }}>
                        <span>{m.nome}</span>
                        <span className="text-xs whitespace-nowrap">~{reais(m.custo_estimado)}</span>
                      </span>
                      <span className="block text-xs" style={{ color: "var(--text-muted)" }}>{m.descricao}</span>
                    </button>
                  );
                })}
              </div>
            );
          })}
          <p className="px-2 pt-1 text-[11px] border-t" style={{ color: "var(--text-faint)", borderColor: "var(--border-soft)" }}>
            Custo estimado de uma pergunta como a proposta de critérios. Serve para comparar; o valor real está em Gasto com IA.
          </p>
          {erro && <p role="alert" className="px-2 py-1 text-xs" style={{ color: "var(--negative)" }}>{erro}</p>}
        </div>
      )}
    </div>
  );
}
