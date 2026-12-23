"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

interface Acao {
  id: number;
  criado_em: string;
  acao: string;
  dados: Record<string, unknown>;
  deu_certo: boolean;
  detalhe: string | null;
}

const NOMES: Record<string, string> = {
  incluir_na_watchlist: "Incluiu na watchlist",
  remover_da_watchlist: "Removeu da watchlist",
  criar_alerta: "Criou alerta",
  registrar_tese: "Registrou tese",
  atualizar_tese: "Atualizou tese",
  responder_tese: "Respondeu à tese",
  propor_criterios_da_tese: "Propôs critérios",
  anotar_no_diario: "Anotou no diário",
  responder_ao_radar: "Respondeu ao radar",
};

const CAMPOS_EM_REAIS = new Set(["preco_de_entrada", "stop", "preco"]);

function resumo(a: Acao): string {
  return Object.entries(a.dados)
    .map(([k, v]) => {
      const emReais = CAMPOS_EM_REAIS.has(k) || (k === "valor" && a.dados.tipo === "preco");
      const texto = Array.isArray(v) ? `${v.length} itens` : emReais ? `R$ ${String(v).replace(".", ",")}` : String(v);
      return `${k.replaceAll("_", " ")}: ${texto}`;
    })
    .join(" · ");
}

export default function ConectorClaude() {
  useValoresOcultos(); // redesenha quando o olho muda
  const [acoes, setAcoes] = useState<Acao[] | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [copiado, setCopiado] = useState(false);
  const [endereco, setEndereco] = useState("");

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- o endereço só existe no navegador
    setEndereco(`${window.location.origin}/conector/mcp`);
    apiFetch<Acao[]>("/conector/acoes").then(setAcoes).catch((e: Error) => setErro(e.message));
  }, []);

  async function copiar() {
    try {
      await navigator.clipboard.writeText(endereco);
      setCopiado(true);
      setTimeout(() => setCopiado(false), 2000);
    } catch {
      setErro("Não consegui copiar. Selecione o endereço e copie à mão.");
    }
  }

  return (
    <div className="space-y-5 text-sm" style={{ color: "var(--text-body)" }}>
      <section className="space-y-2">
        <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>Conectar o Claude</h2>
        <p>
          No Claude, abra Configurações, Conectores, Adicionar conector personalizado. Cole o endereço abaixo e entre com a
          mesma conta Google deste app.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <code className="rounded border px-3 py-2 text-xs break-all" style={{ borderColor: "var(--border)", background: "var(--bg-app)" }}>
            {endereco}
          </code>
          <button onClick={copiar} className="rounded-lg border px-3 py-2 text-xs font-semibold"
            style={{ borderColor: "var(--border)", color: "var(--accent-strong)" }}>
            {copiado ? "Copiado" : "Copiar"}
          </button>
        </div>
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          O Claude consulta tudo e grava só o que você mandar. Ele não registra compra ou venda, não apaga dados e não aprova
          critérios de tese.
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>O que o Claude gravou</h2>
        {erro && <p role="alert" className="text-xs" style={{ color: "var(--negative)" }}>{erro}</p>}
        {acoes?.length === 0 && <p style={{ color: "var(--text-muted)" }}>Nada ainda.</p>}
        {!!acoes?.length && (
          <ul className="space-y-2">
            {acoes.map((a) => (
              <li key={a.id} className="border-t pt-2" style={{ borderColor: "var(--border-soft)" }}>
                <strong>{NOMES[a.acao] ?? a.acao}</strong>{" "}
                <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                  {new Date(a.criado_em).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}
                </span>
                {!a.deu_certo && <span className="text-xs" style={{ color: "var(--negative)" }}> · não gravou: {a.detalhe}</span>}
                <span className="block text-xs break-words" style={{ color: "var(--text-muted)" }}>{textoSemReais(resumo(a))}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
