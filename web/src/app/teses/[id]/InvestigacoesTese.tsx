"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

interface Leitura {
  quem: string;
  efeito: "NENHUM" | "REFORCA" | "ENFRAQUECE" | "INVALIDA";
  resumo: string;
  citacoes: { trecho: string; por_que: string }[];
  sustentada: boolean;
  descartes: string[];
}

interface Investigacao {
  id: number;
  titulo: string;
  url: string | null;
  resultado: "SEM_EFEITO" | "REFORCA" | "DUVIDA" | "CHAMADA" | "SEM_TEXTO" | "ERRO";
  resumo: string;
  criado_em: string;
  so_manchetes: boolean;
  leituras: Leitura[];
}

interface Pergunta {
  id: number;
  pergunta: string;
  estado: "ABERTA" | "RESPONDIDA" | "DISPENSADA";
  resposta: string | null;
}

const RESULTADO: Record<Investigacao["resultado"], { nome: string; cor: string }> = {
  SEM_EFEITO: { nome: "Não muda a tese", cor: "var(--text-muted)" },
  REFORCA: { nome: "Reforça a tese", cor: "var(--positive)" },
  DUVIDA: { nome: "Em dúvida", cor: "var(--warning)" },
  CHAMADA: { nome: "Pede sua revisão", cor: "var(--negative)" },
  SEM_TEXTO: { nome: "Não consegui ler", cor: "var(--text-muted)" },
  ERRO: { nome: "Análise falhou", cor: "var(--text-muted)" },
};

const EFEITO: Record<Leitura["efeito"], string> = {
  NENHUM: "não muda a tese", REFORCA: "reforça a tese", ENFRAQUECE: "enfraquece a tese", INVALIDA: "derruba a tese",
};

const NO_INICIO = 5;

export default function InvestigacoesTese({ teseId }: { teseId: number }) {
  useValoresOcultos(); // redesenha quando o olho muda
  const [itens, setItens] = useState<Investigacao[] | null>(null);
  const [perguntas, setPerguntas] = useState<Pergunta[]>([]);
  const [todas, setTodas] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<{ investigacoes: Investigacao[]; perguntas: Pergunta[] }>(`/teses/${teseId}/investigacoes`)
      .then((r) => { setItens(r.investigacoes); setPerguntas(r.perguntas); })
      .catch((e: Error) => setErro(e.message));
  }, [teseId]);

  async function dispensar(id: number) {
    setErro(null);
    try {
      await apiFetch(`/teses/perguntas/${id}/dispensar`, { method: "POST" });
      setPerguntas((ps) => ps.map((p) => (p.id === id ? { ...p, estado: "DISPENSADA" } : p)));
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Não consegui dispensar a pergunta.");
    }
  }

  const abertas = perguntas.filter((p) => p.estado === "ABERTA");
  const respondidas = perguntas.filter((p) => p.estado === "RESPONDIDA");

  return (
    <section
      className="rounded-xl border px-5 py-5 space-y-4"
      style={{ borderColor: "var(--border)", background: "var(--bg-card)", boxShadow: "0 1px 3px rgba(61,54,41,0.06)" }}
    >
      <div>
        <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>O que o app leu sobre esta tese</h2>
        <p className="text-xs mt-0.5" style={{ color: "var(--text-muted)" }}>
          Cada documento passa por duas análises separadas. Manchetes ganham a segunda só quando a primeira vê algo. Só chamo você quando algo muda a tese.
        </p>
      </div>
      {erro && <p role="alert" className="text-xs" style={{ color: "var(--negative)" }}>{erro}</p>}

      {itens?.length === 0 && (
        <p className="text-sm" style={{ color: "var(--text-muted)" }}>Nada lido ainda. A leitura começa no próximo documento relevante.</p>
      )}

      {abertas.length > 0 && (
        <div>
          <h3 className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>Perguntas em aberto</h3>
          <ul className="mt-1 space-y-2">
            {abertas.map((p) => (
              <li key={p.id} className="flex items-start justify-between gap-3 text-sm" style={{ color: "var(--text-body)" }}>
                <span>{textoSemReais(p.pergunta)}</span>
                <button onClick={() => dispensar(p.id)} className="shrink-0 text-xs underline" style={{ color: "var(--text-muted)" }}>
                  Dispensar
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {!!itens?.length && (
        <ul className="space-y-3">
          {(todas ? itens : itens.slice(0, NO_INICIO)).map((i) => (
            <li key={i.id} className="text-sm border-t pt-3" style={{ borderColor: "var(--border-soft)", color: "var(--text-body)" }}>
              <div className="text-xs" style={{ color: "var(--text-muted)" }}>
                <strong style={{ color: RESULTADO[i.resultado].cor }}>{RESULTADO[i.resultado].nome}</strong>
                {" · "}{new Date(i.criado_em).toLocaleDateString("pt-BR")}{" · "}
                {i.url ? <a href={i.url} target="_blank" rel="noreferrer" className="underline break-words">{i.titulo}</a> : i.titulo}
              </div>
              <p className="mt-1">{textoSemReais(i.resumo)}</p>
              {i.leituras.length > 0 && (
                <details className="mt-1">
                  <summary className="text-xs cursor-pointer" style={{ color: "var(--text-muted)" }}>{i.leituras.length > 1 ? "Ver as duas análises e os trechos" : "Ver a análise"}</summary>
                  <div className="mt-2 space-y-3">
                    {i.leituras.map((l) => (
                      <div key={l.quem} className="text-xs space-y-1">
                        <p>
                          <strong>{l.quem}:</strong> {EFEITO[l.efeito]}{!l.sustentada && " (descartada: sem trecho confirmado)"}. {textoSemReais(l.resumo)}
                        </p>
                        {l.citacoes.map((c, n) => (
                          <blockquote key={n} className="border-l-2 pl-2" style={{ borderColor: "var(--border)" }}>
                            “{textoSemReais(c.trecho)}” <span style={{ color: "var(--text-muted)" }}>{textoSemReais(c.por_que)}</span>
                          </blockquote>
                        ))}
                        {l.descartes.map((d, n) => <p key={n} style={{ color: "var(--warning)" }}>{d}</p>)}
                      </div>
                    ))}
                    {i.so_manchetes && <p className="text-xs" style={{ color: "var(--text-muted)" }}>Só as manchetes foram lidas, não as matérias.</p>}
                  </div>
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
      {!todas && (itens?.length ?? 0) > NO_INICIO && (
        <button onClick={() => setTodas(true)} className="text-xs underline" style={{ color: "var(--text-muted)" }}>
          Ver todas ({itens!.length})
        </button>
      )}

      {respondidas.length > 0 && (
        <details>
          <summary className="text-xs cursor-pointer" style={{ color: "var(--text-muted)" }}>Perguntas já respondidas ({respondidas.length})</summary>
          <ul className="mt-2 space-y-2 text-xs">
            {respondidas.map((p) => <li key={p.id}><strong>{textoSemReais(p.pergunta)}</strong><span className="block">{textoSemReais(p.resposta)}</span></li>)}
          </ul>
        </details>
      )}
    </section>
  );
}
