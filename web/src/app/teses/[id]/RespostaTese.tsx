"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

type Resposta = "MANTER" | "AJUSTAR" | "ENCERRAR" | "ADIAR";

interface Chamada {
  id: number;
  motivo: string;
  estado: "ABERTA" | "ADIADA" | "RESPONDIDA";
  resposta: Resposta | null;
  comentario: string | null;
  adiada_ate: string | null;
  aberta_em: string;
  respondida_em: string | null;
}

const OPCOES: Record<Resposta, { nome: string; feito: string; pergunta: string; obrigatorio: boolean; botao: string }> = {
  MANTER: { nome: "Manter", feito: "Mantida", pergunta: "Quer anotar o motivo? (opcional)", obrigatorio: false, botao: "Manter a tese" },
  AJUSTAR: { nome: "Ajustar", feito: "Ajustada", pergunta: "O que mudou na tese?", obrigatorio: true, botao: "Registrar o ajuste" },
  ENCERRAR: { nome: "Encerrar", feito: "Encerrada", pergunta: "O que você aprendeu? Uma frase basta.", obrigatorio: true, botao: "Encerrar a tese" },
  ADIAR: { nome: "Adiar", feito: "Adiada", pergunta: "Quer anotar o que está esperando? (opcional)", obrigatorio: false, botao: "Adiar" },
};

const campo = { background: "var(--bg-app)", borderColor: "var(--border)", color: "var(--text-body)" };
const dia = (iso: string) => new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleDateString("pt-BR");

function amanha(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return d.toLocaleDateString("sv-SE"); // AAAA-MM-DD no fuso do navegador
}

export default function RespostaTese({ teseId, ativa, onEncerrada, onRespondida }: {
  teseId: number; ativa: boolean; onEncerrada: (licao: string) => void; onRespondida?: () => void;
}) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [chamadas, setChamadas] = useState<Chamada[]>([]);
  const [escolha, setEscolha] = useState<Resposta | null>(null);
  const [texto, setTexto] = useState("");
  const [ate, setAte] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<Chamada[]>(`/teses/${teseId}/chamadas`).then(setChamadas).catch((e: Error) => setErro(e.message));
  }, [teseId]);

  const abertas = chamadas.filter((c) => c.estado === "ABERTA");
  const adiadas = chamadas.filter((c) => c.estado === "ADIADA");
  const respondidas = chamadas.filter((c) => c.estado === "RESPONDIDA");
  const op = escolha ? OPCOES[escolha] : null;
  const pronto = !!op && (!op.obrigatorio || texto.trim() !== "") && (escolha !== "ADIAR" || ate !== "");

  async function enviar() {
    if (!escolha || !pronto) return;
    setEnviando(true);
    setErro(null);
    try {
      const r = await apiFetch<{ chamadas: Chamada[] }>(`/teses/${teseId}/responder`, {
        method: "POST",
        body: JSON.stringify({ resposta: escolha, comentario: texto, adiar_ate: escolha === "ADIAR" ? ate : null }),
      });
      setChamadas(r.chamadas);
      if (escolha === "ENCERRAR") onEncerrada(texto.trim());
      setEscolha(null);
      setTexto("");
      setAte("");
      onRespondida?.();
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Não consegui registrar a resposta.");
    } finally {
      setEnviando(false);
    }
  }

  if (!ativa && chamadas.length === 0) return null;

  return (
    <section
      className="rounded-xl border px-5 py-5 space-y-3"
      style={{
        borderColor: ativa && abertas.length ? "var(--accent)" : "var(--border)",
        background: "var(--bg-card)",
        boxShadow: "0 1px 3px rgba(61,54,41,0.06)",
      }}
    >
      <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
        {ativa && abertas.length ? "Esta tese espera sua resposta" : "Revisão da tese"}
      </h2>

      {ativa && abertas.length > 0 && (
        <ul className="space-y-1">
          {abertas.map((c) => (
            <li key={c.id} className="text-sm" style={{ color: "var(--text-body)" }}>
              {textoSemReais(c.motivo)} <span className="text-xs" style={{ color: "var(--text-faint)" }}>({dia(c.aberta_em)})</span>
            </li>
          ))}
        </ul>
      )}
      {ativa && adiadas.map((c) => (
        <p key={c.id} className="text-xs" style={{ color: "var(--text-muted)" }}>
          Adiada até {c.adiada_ate && dia(c.adiada_ate)}: {textoSemReais(c.comentario || c.motivo)}
        </p>
      ))}

      {ativa && (
        <>
          <div className="flex flex-wrap gap-2">
            {(Object.keys(OPCOES) as Resposta[]).map((r) => (
              <button
                key={r}
                onClick={() => { setEscolha(escolha === r ? null : r); setErro(null); }}
                aria-pressed={escolha === r}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border"
                style={{
                  borderColor: escolha === r ? "var(--accent)" : "var(--border)",
                  color: escolha === r ? "var(--accent-strong)" : "var(--text-body)",
                  background: escolha === r ? "rgba(193,95,60,0.12)" : "transparent",
                }}
              >
                {OPCOES[r].nome}
              </button>
            ))}
          </div>
          {op && (
            <div className="space-y-2">
              {escolha === "ADIAR" && (
                <label className="block text-xs" style={{ color: "var(--text-muted)" }}>
                  Voltar ao assunto em
                  <input type="date" min={amanha()} value={ate} onChange={(e) => setAte(e.target.value)}
                    className="block mt-1 rounded-lg border px-3 py-2 text-sm" style={campo} />
                </label>
              )}
              <label className="block text-xs" style={{ color: "var(--text-muted)" }}>
                {op.pergunta}
                <textarea rows={2} value={texto} onChange={(e) => setTexto(e.target.value)}
                  className="block mt-1 w-full rounded-lg border px-3 py-2 text-sm resize-none" style={campo} />
              </label>
              {escolha === "ENCERRAR" && (
                <p className="text-xs" style={{ color: "var(--text-faint)" }}>
                  Encerrar para o acompanhamento da tese. Não registra venda nem mexe na posição.
                </p>
              )}
              <button onClick={enviar} disabled={!pronto || enviando}
                className="rounded-lg px-4 py-1.5 text-sm font-semibold disabled:opacity-50"
                style={{ background: "var(--accent)", color: "var(--bg-card)" }}>
                {enviando ? "Salvando…" : op.botao}
              </button>
            </div>
          )}
        </>
      )}
      {erro && <p role="alert" className="text-xs" style={{ color: "var(--negative)" }}>{erro}</p>}

      {respondidas.length > 0 && (
        <div className="pt-2 border-t" style={{ borderColor: "var(--border-soft)" }}>
          <h3 className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>Respostas anteriores</h3>
          <ul className="mt-1 space-y-1.5">
            {respondidas.map((c) => (
              <li key={c.id} className="text-xs" style={{ color: "var(--text-muted)" }}>
                <strong>{c.resposta && OPCOES[c.resposta].feito}</strong> em {c.respondida_em && dia(c.respondida_em)} · {textoSemReais(c.motivo)}
                {c.comentario && <span className="block" style={{ color: "var(--text-body)" }}>{textoSemReais(c.comentario)}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
