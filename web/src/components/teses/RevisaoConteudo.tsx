"use client";

import { textoSemReais, useValoresOcultos } from "@/lib/valores";

export interface Revisao {
  tese_id: number;
  ticker: string;
  bloco_ips: string | null;
  racional: string;
  rotulo: string;
  criado_em: string;
  frase: string;
  resultado_posicao: number | null;
  indicadores: { nome: string; agora: string; ano_antes: string | null; rumo: "MELHOROU" | "PIOROU" | "ESTAVEL" | null }[];
  criterios: { descricao: string; situacao: string; valor: string | null }[];
  criterios_propostos: number;
  lidos: number;
  leituras: { titulo: string; resultado: string; resumo: string; url: string | null }[];
  perguntas: string[];
  ultima_resposta: { resposta: string; comentario: string | null; em: string } | null;
}

const RUMO = {
  MELHOROU: { nome: "melhorou", cor: "var(--positive)" },
  PIOROU: { nome: "piorou", cor: "var(--negative)" },
  ESTAVEL: { nome: "estável", cor: "var(--text-muted)" },
};
const SITUACAO: Record<string, { nome: string; cor: string }> = {
  OK: { nome: "dentro do limite", cor: "var(--positive)" },
  ATENCAO: { nome: "perto do limite", cor: "var(--warning)" },
  ACIONADO: { nome: "acionado", cor: "var(--negative)" },
  SEM_DADO: { nome: "sem dado", cor: "var(--text-muted)" },
  MANUAL: { nome: "você acompanha", cor: "var(--text-muted)" },
};
const LEITURA: Record<string, string> = { CHAMADA: "Pediu revisão", DUVIDA: "Em dúvida", REFORCA: "Reforça" };
const FEITO: Record<string, string> = { MANTER: "manteve", AJUSTAR: "ajustou", ENCERRAR: "encerrou", ADIAR: "adiou" };

const titulo = "text-xs font-semibold";
const mono = { fontFamily: "var(--font-plex-mono)" };

export default function RevisaoConteudo({ r }: { r: Revisao }) {
  useValoresOcultos(); // redesenha quando o olho muda
  return (
    <div className="space-y-4 text-sm" style={{ color: "var(--text-body)" }}>
      {r.racional && (
        <div>
          <h4 className={titulo} style={{ color: "var(--text-muted)" }}>Sua tese</h4>
          <p className="line-clamp-4">{textoSemReais(r.racional)}</p>
        </div>
      )}

      {r.indicadores.length > 0 && (
        <div>
          <h4 className={titulo} style={{ color: "var(--text-muted)" }}>Contra um ano antes, em 12 meses</h4>
          <ul>
            {r.indicadores.map((i) => (
              <li key={i.nome} className="flex flex-wrap justify-between gap-x-3 border-t py-1.5" style={{ borderColor: "var(--border-soft)" }}>
                <span>{i.nome}</span>
                <span style={mono} className="text-xs">
                  {i.ano_antes ? `${i.ano_antes} → ` : ""}<strong>{i.agora}</strong>
                  {i.rumo && <span className="ml-2" style={{ color: RUMO[i.rumo].cor }}>{RUMO[i.rumo].nome}</span>}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <h4 className={titulo} style={{ color: "var(--text-muted)" }}>Critérios</h4>
        {r.criterios.length === 0 ? (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            {r.criterios_propostos > 0 ? `${r.criterios_propostos} propostos esperam sua aprovação na tela da tese.` : "Nenhum critério medido nesta tese."}
          </p>
        ) : (
          <ul>
            {r.criterios.map((c) => (
              <li key={c.descricao} className="flex flex-wrap justify-between gap-x-3 border-t py-1.5" style={{ borderColor: "var(--border-soft)" }}>
                <span>{textoSemReais(c.descricao)}</span>
                <span className="text-xs" style={{ color: SITUACAO[c.situacao]?.cor }}>{c.valor && `${c.valor} · `}{SITUACAO[c.situacao]?.nome ?? c.situacao}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <h4 className={titulo} style={{ color: "var(--text-muted)" }}>O que o app leu</h4>
        {r.leituras.length === 0 && (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            {r.lidos ? `${r.lidos} ${r.lidos === 1 ? "leitura, que não mexe" : "leituras, nenhuma mexe"} com a tese.` : "Nenhuma leitura no período."}
          </p>
        )}
        <ul className="space-y-2">
          {r.leituras.map((l) => (
            <li key={l.titulo}>
              <p className="line-clamp-4">
                <strong className="text-xs">{LEITURA[l.resultado] ?? l.resultado}:</strong> {textoSemReais(l.resumo)}
              </p>
              {l.url && <><a href={l.url} target="_blank" rel="noreferrer" className="text-xs underline whitespace-nowrap">abrir documento</a></>}
            </li>
          ))}
        </ul>
      </div>

      {r.perguntas.length > 0 && (
        <div>
          <h4 className={titulo} style={{ color: "var(--text-muted)" }}>Perguntas sem resposta</h4>
          <ul className="list-disc pl-4 space-y-1">{r.perguntas.map((p) => <li key={p}>{textoSemReais(p)}</li>)}</ul>
        </div>
      )}

      {r.ultima_resposta && (
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          Na última vez, em {new Date(`${r.ultima_resposta.em}T12:00:00`).toLocaleDateString("pt-BR")}, você {FEITO[r.ultima_resposta.resposta]}
          {r.ultima_resposta.comentario && `: “${textoSemReais(r.ultima_resposta.comentario)}”`}.
        </p>
      )}
    </div>
  );
}
