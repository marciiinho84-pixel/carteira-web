"use client";

import React, {
  useState,
  useEffect,
  useRef,
  useCallback,
} from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import AutomacaoSettings from "@/components/maestro/AutomacaoSettings";
import BotaoValores from "@/components/BotaoValores";
import SeletorModelo from "@/components/maestro/SeletorModelo";
import TextoMaestro from "@/components/maestro/TextoMaestro";
import { useAutomacao } from "@/lib/automacao";
import { useDitado } from "@/lib/ditado";
import { gastoIA, reais, COR_SITUACAO_GASTO, type GastoIA } from "@/lib/api";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ?? "https://minhacarteira.duckdns.org/api/v1";

function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("carteira_token");
}

// ── Tipos ────────────────────────────────────────────────────────────────────

interface AGEvent {
  type: string;
  messageId?: string;
  toolCallId?: string;
  toolCallName?: string;
  delta?: string;
  role?: string;
  parentMessageId?: string;
  result?: string;
  conversaId?: number;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  toolCalls?: ToolCallState[];
}

interface ToolCallState {
  id: string;
  name: string;
  args: string;
  done: boolean;
  result?: string;
}

// ── Conversa sidebar ─────────────────────────────────────────────────────────

interface Conversa {
  id: number;
  titulo: string;
  criado_em?: string;
  total_msgs?: number;
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function formatTime(iso: string | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString("pt-BR", { day: "2-digit", month: "short" });
}

// ── Consultas do Maestro ────────────────────────────────────────────────────────

// O que cada consulta significa para quem lê; sem tradução, usa o nome sem "_"
const CONSULTAS: Record<string, string> = {
  analise_aderencia_setorial: "aderência à política",
  analise_fundamentalista: "fundamentos",
  analise_tecnica: "análise técnica",
  atualizar_tese: "atualização da tese",
  comparar_multiplos: "comparação de múltiplos",
  consultar_contexto_tese: "situação da tese",
  consultar_diario_decisoes: "diário de decisões",
  consultar_eventos_corporativos: "eventos das empresas",
  consultar_fundamentos: "fundamentos",
  consultar_glossario: "glossário",
  consultar_indicadores_balanco: "balanços oficiais",
  consultar_macro: "juros, inflação e dólar",
  consultar_teses: "teses",
  contexto_setorial: "momento do setor",
  criar_alerta: "criação de alerta",
  disciplina_caixa: "disciplina de caixa",
  divergencias_dito_feito: "dito e feito",
  forcar_coleta: "atualização dos dados",
  grafico_tecnico: "gráfico",
  impacto_macro: "impacto do cenário",
  incluir_watchlist: "inclusão na watchlist",
  invalidar_tese: "encerramento da tese",
  ler_documento_oficial: "documento oficial na CVM",
  listar_alertas: "alertas",
  listar_documentos_oficiais: "documentos oficiais na CVM",
  noticias_ativos: "notícias",
  obter_analise_rv: "renda variável",
  obter_atribuicao: "origem do retorno",
  obter_brinson: "alocação e seleção",
  obter_cotacao: "cotação",
  obter_diario: "diário",
  obter_fundamentos: "fundamentos",
  obter_performance: "rentabilidade",
  obter_posicoes: "posições",
  obter_sinais: "sinais",
  obter_watchlist: "watchlist",
  perfil_comportamental: "seu perfil de decisão",
  pesquisar_web: "pesquisa na internet",
  propor_criterios_tese: "proposta de critérios",
  regime_mercado: "momento do mercado",
  registrar_decisao_diario: "registro no diário",
  registrar_tese: "registro da tese",
  remover_watchlist: "remoção da watchlist",
  risco_carteira: "risco da carteira",
  screening_fundamentalista: "filtro de ações",
  verificar_alertas: "alertas",
  vieses_comportamentais: "vieses de decisão",
};

const nomeConsulta = (t: ToolCallState) => CONSULTAS[t.name] ?? t.name.replaceAll("_", " ");

function Consultas({ tools }: { tools: ToolCallState[] }) {
  const atual = tools.find((t) => !t.done);
  const nomes = [...new Set(tools.map(nomeConsulta))];
  return (
    <details className="mb-2 text-xs" style={{ color: "var(--text-muted)" }}>
      <summary className="cursor-pointer">
        {atual ? `Consultando: ${nomeConsulta(atual)}…` : `Consultou ${nomes.length === 1 ? nomes[0] : `${nomes.length} fontes de dados`}`}
      </summary>
      <ul className="mt-1 pl-4 list-disc space-y-0.5">
        {nomes.map((n) => <li key={n}>{n}</li>)}
      </ul>
    </details>
  );
}

// arquivo do gráfico técnico, quando a consulta já devolveu um
function graficoDe(tool: ToolCallState): string | null {
  if (tool.name !== "grafico_tecnico" || !tool.result) return null;
  try {
    return (JSON.parse(tool.result).arquivo as string | undefined)?.split("/").pop() ?? null;
  } catch {
    return null;
  }
}

// ── MessageBubble ─────────────────────────────────────────────────────────────

function MessageBubble({ msg }: { msg: ChatMessage }) {
  if (msg.role === "user") {
    return (
      <div className="flex justify-end">
        <div
          className="max-w-[85%] rounded-2xl px-4 py-2.5 border text-[15px] leading-relaxed whitespace-pre-wrap break-words"
          style={{ background: "rgba(193,95,60,0.12)", borderColor: "rgba(193,95,60,0.3)", color: "var(--text-primary)" }}
        >
          {textoSemReais(msg.content)}
        </div>
      </div>
    );
  }
  const tools = msg.toolCalls ?? [];
  const graficos = tools.map(graficoDe).filter((a) => a !== null);
  if (!msg.content && !tools.length) return null; // ainda pensando: o indicador já aparece
  return (
    <div>
      {tools.length > 0 && <Consultas tools={tools} />}
      {graficos.map((arquivo) => (
        <div key={arquivo} className="my-3 rounded-lg overflow-hidden border" style={{ borderColor: "var(--border)" }}>
          <iframe
            src={`${API_BASE}/charts/${arquivo}`}
            className="w-full border-0"
            style={{ height: "920px" }}
            title="Gráfico técnico"
          />
        </div>
      ))}
      {msg.content && <TextoMaestro texto={msg.content} />}
    </div>
  );
}

// ── Main Page ─────────────────────────────────────────────────────────────────

export default function MaestroPage() {
  useValoresOcultos(); // redesenha quando o olho muda
  const router = useRouter();
  const { config: automacaoConfig, nivelMaximo } = useAutomacao();

  const [conversas, setConversas] = useState<Conversa[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string>(() =>
    typeof window !== "undefined"
      ? (localStorage.getItem("maestro_thread_id") ?? crypto.randomUUID())
      : crypto.randomUUID()
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  // o ditado só preenche o campo: quem envia é o usuário
  const ditado = useDitado(setInput);
  const cancelarDitado = ditado.cancelar;
  const [gasto, setGasto] = useState<GastoIA | null>(null);
  // relê ao abrir e ao fim de cada resposta, que é quando o gasto muda
  useEffect(() => {
    if (!streaming) gastoIA().then(setGasto).catch(() => setGasto(null));
  }, [streaming]);
  const [showSettings, setShowSettings] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [renamingId, setRenamingId] = useState<number | null>(null);
  const [renameValue, setRenameValue] = useState("");

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Scroll to bottom
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // A altura acompanha o texto também quando ele vem do ditado
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 120) + "px";
    if (el.scrollHeight > 120) el.scrollTop = el.scrollHeight;
  }, [input]);

  // Save thread_id
  useEffect(() => {
    if (typeof window !== "undefined") {
      localStorage.setItem("maestro_thread_id", activeThreadId);
    }
  }, [activeThreadId]);

  // Check auth
  useEffect(() => {
    const token = getToken();
    if (!token) {
      router.push("/login");
    }
  }, [router]);

  // Botões "Perguntar ao Maestro" chegam com ?q=. Só preenche: quem envia é o
  // usuário. O parâmetro sai da URL para não voltar ao recarregar a página.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("q");
    if (!q) return;
    setInput(q);
    window.history.replaceState(null, "", window.location.pathname);
    textareaRef.current?.focus();
  }, []);

  // Abre sidebar por padrão no desktop
  useEffect(() => {
    if (window.innerWidth >= 768) setSidebarOpen(true);
  }, []);

  // No celular a lista cobre a conversa: escolher uma já fecha a lista
  const fecharListaNoCelular = useCallback(() => {
    if (window.innerWidth < 768) setSidebarOpen(false);
  }, []);

  // Load conversas
  const loadConversas = useCallback(async () => {
    try {
      const token = getToken();
      const res = await fetch(`${API_BASE}/conversas`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (res.ok) {
        const data = await res.json();
        setConversas(data.conversas ?? data ?? []);
      }
    } catch {
      // silently fail
    }
  }, []);

  useEffect(() => {
    loadConversas();
  }, [loadConversas]);

  // ── Send message ──────────────────────────────────────────────────────────

  const sendMessage = useCallback(
    async (userText: string) => {
      if (!userText.trim() || streaming) return;

      const userMsg: ChatMessage = {
        id: crypto.randomUUID(),
        role: "user",
        content: userText.trim(),
      };

      const assistantMsgId = crypto.randomUUID();
      const assistantMsg: ChatMessage = {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        toolCalls: [],
      };

      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      cancelarDitado();
      setInput("");
      setStreaming(true);

      // Build messages for API (exclude empty placeholders)
      const history = [...messages, userMsg].map((m) => ({
        role: m.role,
        content: m.content,
      }));

      const token = getToken();
      const controller = new AbortController();
      abortRef.current = controller;

      try {
        const res = await fetch(`${API_BASE}/maestro/chat`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({
            messages: history,
            thread_id: activeThreadId,
            nivel_automacao: automacaoConfig,
          }),
          signal: controller.signal,
        });

        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: res.statusText }));
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId
                ? { ...m, content: `Erro: ${err.detail ?? res.statusText}` }
                : m
            )
          );
          return;
        }

        const reader = res.body?.getReader();
        if (!reader) return;

        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() ?? "";

          for (const line of lines) {
            if (!line.startsWith("data: ")) continue;
            const json = line.slice(6).trim();
            if (!json) continue;

            let event: AGEvent;
            try {
              event = JSON.parse(json) as AGEvent;
            } catch {
              continue;
            }

            // CONVERSA_ID: backend criou conversa no DB → atualiza thread_id
            if (event.type === "CONVERSA_ID" && event.conversaId) {
              setActiveThreadId(String(event.conversaId));
            }

            setMessages((prev) => {
              const idx = prev.findIndex((m) => m.id === assistantMsgId);
              if (idx === -1) return prev;
              const msg = { ...prev[idx] };

              switch (event.type) {
                case "TEXT_MESSAGE_CONTENT":
                  msg.content = (msg.content ?? "") + (event.delta ?? "");
                  break;

                case "TOOL_CALL_START":
                  msg.toolCalls = [
                    ...(msg.toolCalls ?? []),
                    {
                      id: event.toolCallId ?? "",
                      name: event.toolCallName ?? "",
                      args: "",
                      done: false,
                    },
                  ];
                  break;

                case "TOOL_CALL_ARGS_DELTA": {
                  const tcs = (msg.toolCalls ?? []).map((tc) =>
                    tc.id === event.toolCallId
                      ? { ...tc, args: tc.args + (event.delta ?? "") }
                      : tc
                  );
                  msg.toolCalls = tcs;
                  break;
                }

                case "TOOL_CALL_END": {
                  const tcs = (msg.toolCalls ?? []).map((tc) =>
                    tc.id === event.toolCallId ? { ...tc, done: true } : tc
                  );
                  msg.toolCalls = tcs;
                  break;
                }

                case "TOOL_CALL_RESULT": {
                  const tcs = (msg.toolCalls ?? []).map((tc) =>
                    tc.id === event.toolCallId
                      ? { ...tc, result: event.result ?? "" }
                      : tc
                  );
                  msg.toolCalls = tcs;
                  break;
                }
              }

              const next = [...prev];
              next[idx] = msg;
              return next;
            });
          }
        }
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId
                ? {
                    ...m,
                    content: `Erro de conexão: ${(err as Error).message}`,
                  }
                : m
            )
          );
        }
      } finally {
        setStreaming(false);
        abortRef.current = null;
        loadConversas();
      }
    },
    [messages, streaming, activeThreadId, automacaoConfig, loadConversas, cancelarDitado]
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage(input);
    }
  };

  const newConversation = () => {
    const id = crypto.randomUUID();
    setActiveThreadId(id);
    setMessages([]);
    fecharListaNoCelular();
  };

  // 9a: carregar mensagens de uma conversa existente do DB
  const openConversation = useCallback(async (convId: number) => {
    setActiveThreadId(String(convId));
    setMessages([]);
    fecharListaNoCelular();
    try {
      const token = getToken();
      const res = await fetch(`${API_BASE}/conversas/${convId}/mensagens`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (res.ok) {
        const data: { role: string; content: string }[] = await res.json();
        setMessages(data.map((m) => ({
          id: crypto.randomUUID(),
          role: m.role as "user" | "assistant",
          content: m.content,
        })));
      }
    } catch {
      // silently fail — conversa abre vazia
    }
  }, [fecharListaNoCelular]);

  // 9c: apagar conversa
  const deleteConversation = useCallback(async (convId: number, e: React.MouseEvent) => {
    e.stopPropagation();
    const token = getToken();
    await fetch(`${API_BASE}/conversas/${convId}`, {
      method: "DELETE",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (activeThreadId === String(convId)) newConversation();
    loadConversas();
  }, [activeThreadId, loadConversas]);  // eslint-disable-line react-hooks/exhaustive-deps

  const startRename = useCallback((convId: number, titulo: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setRenamingId(convId);
    setRenameValue(titulo || "");
  }, []);

  const commitRename = useCallback(async (convId: number) => {
    const token = getToken();
    await fetch(`${API_BASE}/conversas/${convId}/titulo`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ titulo: renameValue.trim() || "Nova conversa" }),
    });
    setRenamingId(null);
    loadConversas();
  }, [renameValue, loadConversas]);

  const stopStreaming = () => {
    abortRef.current?.abort();
    setStreaming(false);
  };

  const NIVEL_COLOR: Record<string, string> = {
    L1: "var(--text-faint)",
    L2: "var(--positive)",
    L3: "var(--warning)",
    L4: "var(--negative)",
  };

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div
      className="flex h-screen overflow-hidden"
      style={{ background: "var(--bg-app)", color: "var(--text-body)" }}
    >
      {/* ── Sidebar ── */}
      {/* Backdrop mobile */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/60 md:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}
      <aside
        className={`fixed md:relative inset-y-0 left-0 z-40 md:z-auto h-full md:h-auto w-64 flex flex-col shrink-0 border-r transition-transform duration-200 md:transition-none ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full md:hidden"
        }`}
        style={{ borderColor: "var(--border)", background: "var(--bg-card-alt)" }}
        >
          {/* Sidebar header */}
          <div className="flex items-center justify-between px-4 py-3 border-b" style={{ borderColor: "var(--border)" }}>
            <span
              className="text-sm font-bold"
              style={{ color: "var(--text-primary)", fontFamily: "var(--font-source-serif)" }}
            >
              Maestro
            </span>
            <button
              onClick={newConversation}
              className="text-xs px-2.5 py-1 rounded-md border font-semibold transition-colors"
              style={{ whiteSpace: "nowrap", color: "var(--accent-strong)", borderColor: "rgba(193,95,60,0.3)", background: "rgba(193,95,60,0.10)" }}
            >
              + Nova
            </button>
          </div>

          {/* Conversations list — 9b: ocultar conversas sem mensagens */}
          <div className="flex-1 overflow-y-auto py-2">
            {conversas.filter((c) => (c.total_msgs ?? 0) > 0).length === 0 ? (
              <p className="text-xs px-4 py-2" style={{ color: "var(--text-faint)" }}>Sem conversas ainda</p>
            ) : (
              conversas
                .filter((c) => (c.total_msgs ?? 0) > 0)
                .map((c) => {
                  const active = activeThreadId === String(c.id);
                  return (
                    <div
                      key={c.id}
                      className="group flex items-center gap-1 pr-1 transition-colors border-l-2"
                      style={{
                        background: active ? "rgba(193,95,60,0.10)" : "transparent",
                        borderColor: active ? "var(--accent)" : "transparent",
                      }}
                    >
                      {renamingId === c.id ? (
                        /* Inline rename input */
                        <input
                          autoFocus
                          className="flex-1 min-w-0 mx-2 my-1 px-2 py-1 text-xs rounded border outline-none"
                          style={{ background: "var(--bg-app)", borderColor: "var(--accent)", color: "var(--text-body)" }}
                          value={renameValue}
                          onChange={(e) => setRenameValue(e.target.value)}
                          onBlur={() => commitRename(c.id)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") commitRename(c.id);
                            if (e.key === "Escape") setRenamingId(null);
                          }}
                        />
                      ) : (
                        /* Normal row */
                        <button
                          onClick={() => openConversation(c.id)}
                          className="flex-1 min-w-0 text-left px-4 py-2.5 text-xs"
                        >
                          <div className="truncate" style={{ color: active ? "var(--text-primary)" : "var(--text-muted)" }}>
                            {textoSemReais(c.titulo) || "Conversa"}
                          </div>
                          {c.criado_em && (
                            <div className="text-[10px] mt-0.5" style={{ color: "var(--text-faint)" }}>
                              {formatTime(c.criado_em)}
                            </div>
                          )}
                        </button>
                      )}
                      {/* Botões de ação (visíveis no hover) */}
                      {renamingId !== c.id && (
                        <div className="opacity-0 group-hover:opacity-100 flex items-center gap-0.5 shrink-0 transition-all">
                          <button
                            onClick={(e) => startRename(c.id, c.titulo || "", e)}
                            className="p-1 rounded transition-colors"
                            style={{ color: "var(--text-faint)" }}
                            onMouseEnter={(e) => (e.currentTarget.style.color = "var(--accent-strong)")}
                            onMouseLeave={(e) => (e.currentTarget.style.color = "var(--text-faint)")}
                            title="Renomear"
                          >
                            ✎
                          </button>
                          <button
                            onClick={(e) => deleteConversation(c.id, e)}
                            className="p-1 rounded transition-colors"
                            style={{ color: "var(--text-faint)" }}
                            onMouseEnter={(e) => (e.currentTarget.style.color = "var(--negative)")}
                            onMouseLeave={(e) => (e.currentTarget.style.color = "var(--text-faint)")}
                            title="Apagar"
                          >
                            ✕
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
            )}
          </div>

          {/* Bottom links */}
          <div className="border-t px-4 py-3 space-y-2" style={{ borderColor: "var(--border)" }}>
            <button
              onClick={() => setShowSettings(!showSettings)}
              className="w-full text-left text-xs transition-colors flex items-center gap-2"
              style={{ whiteSpace: "nowrap", color: "var(--text-muted)" }}
            >
              <span>⚙</span>
              Automação
            </button>
            {gasto && (
              <Link href="/gasto-ia" className="block text-xs hover:underline" style={{ color: COR_SITUACAO_GASTO[gasto.situacao] }}>
                IA este mês: {reais(gasto.total_mes)} de {reais(gasto.teto)}
              </Link>
            )}
            <Link
              href="/sala-de-comando"
              className="block text-xs transition-colors"
              style={{ whiteSpace: "nowrap", color: "var(--text-muted)" }}
            >
              ← Sala de Comando
            </Link>
          </div>
        </aside>

      {/* ── Main area ── */}
      <div className="flex flex-col flex-1 min-w-0">
        {/* Header */}
        <header
          className="flex items-center gap-3 px-4 py-3 border-b shrink-0"
          style={{ borderColor: "var(--border)", background: "var(--bg-app)" }}
        >
          <Link
            href="/sala-de-comando"
            className="transition-colors text-xs px-2 py-1 rounded border"
            style={{ whiteSpace: "nowrap", color: "var(--text-muted)", borderColor: "var(--border)" }}
            title="Voltar ao início"
          >
            ← Home
          </Link>
          <button
            onClick={() => setSidebarOpen(!sidebarOpen)}
            className="transition-colors"
            style={{ color: "var(--text-muted)" }}
          >
            <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>

          <div className="flex items-center gap-2 flex-1 min-w-0">
            <div
              className="w-6 h-6 shrink-0 rounded-full flex items-center justify-center border"
              style={{ background: "rgba(193,95,60,0.14)", borderColor: "rgba(193,95,60,0.3)" }}
            >
              <span className="text-xs font-bold" style={{ color: "var(--accent-strong)" }}>M</span>
            </div>
            <span className="hidden sm:inline text-sm font-medium" style={{ color: "var(--text-primary)" }}>Maestro</span>
            <SeletorModelo bloqueado={streaming} />
          </div>
          <BotaoValores />

          {/* Automação badge */}
          <div
            className="flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-xs font-semibold"
            style={{
              whiteSpace: "nowrap",
              borderColor: NIVEL_COLOR[nivelMaximo],
              color: NIVEL_COLOR[nivelMaximo],
              background: "var(--bg-card)",
            }}
          >
            <span>{nivelMaximo}</span>
          </div>

          {streaming && (
            <button
              onClick={stopStreaming}
              className="text-xs transition-colors"
              style={{ color: "var(--negative)" }}
            >
              Parar
            </button>
          )}
        </header>
        {gasto?.situacao === "ACIMA" && (
          <Link
            href="/gasto-ia"
            className="block px-4 py-2 text-xs border-b"
            style={{ borderColor: "rgba(180,68,44,0.3)", background: "rgba(180,68,44,0.08)", color: "var(--negative)" }}
          >
            O gasto com IA passou do teto do mês ({reais(gasto.total_mes)} de {reais(gasto.teto)}). O Maestro continua
            respondendo, e cada pergunta aumenta o gasto.
          </Link>
        )}

        {/* Settings panel */}
        {showSettings && (
          <div
            className="border-b px-4 py-4"
            style={{ borderColor: "var(--border)", background: "var(--bg-card-alt)" }}
          >
            <AutomacaoSettings />
          </div>
        )}

        {/* Messages */}
        <div className="flex-1 overflow-y-auto px-4 py-4">
          {/* z acima da textura de papel, que senão clareia as letras */}
          <div className="relative z-[21] mx-auto w-full max-w-3xl min-h-full space-y-6">
          {messages.length === 0 && (
            <div className="flex flex-col items-center justify-center h-full text-center gap-4 py-16">
              <div
                className="w-16 h-16 rounded-full flex items-center justify-center border"
                style={{ background: "rgba(193,95,60,0.10)", borderColor: "rgba(193,95,60,0.2)" }}
              >
                <span className="text-2xl font-bold" style={{ color: "var(--accent-strong)" }}>M</span>
              </div>
              <div>
                <p className="font-medium mb-1" style={{ color: "var(--text-primary)" }}>Maestro da Carteira</p>
                <p className="text-sm max-w-sm" style={{ color: "var(--text-muted)" }}>
                  Consulte posições, performance, análise técnica, fundamentos, perfil comportamental
                  e muito mais — com dados reais da sua carteira.
                </p>
              </div>
              <div className="grid grid-cols-2 gap-2 max-w-sm">
                {[
                  "Como está minha aderência ao IPS?",
                  "Analise a performance do mês",
                  "Quais são os vieses comportamentais detectados?",
                  "Qual o regime de mercado atual?",
                ].map((suggestion) => (
                  <button
                    key={suggestion}
                    onClick={() => sendMessage(suggestion)}
                    className="text-left text-xs p-3 rounded-lg border transition-colors"
                    style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                    onMouseEnter={(e) => { e.currentTarget.style.borderColor = "rgba(193,95,60,0.4)"; e.currentTarget.style.background = "var(--bg-card)"; e.currentTarget.style.color = "var(--text-body)"; }}
                    onMouseLeave={(e) => { e.currentTarget.style.borderColor = "var(--border)"; e.currentTarget.style.background = "transparent"; e.currentTarget.style.color = "var(--text-muted)"; }}
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg) => (
            <MessageBubble key={msg.id} msg={msg} />
          ))}

          {/* Streaming indicator */}
          {streaming && (
            <div role="status" aria-label="O Maestro está respondendo">
                <span className="inline-flex gap-1">
                  {[0, 150, 300].map((delay) => (
                    <span
                      key={delay}
                      className="w-1.5 h-1.5 rounded-full animate-bounce"
                      style={{ background: "var(--accent)", animationDelay: `${delay}ms` }}
                    />
                  ))}
                </span>
            </div>
          )}

          <div ref={messagesEndRef} />
          </div>
        </div>

        {/* Input */}
        <div
          className="px-4 py-3 border-t shrink-0"
          style={{ borderColor: "var(--border)", background: "var(--bg-app)" }}
        >
          <div
            className="flex items-end gap-2 rounded-xl border p-2"
            style={{ borderColor: "var(--border)", background: "var(--bg-card)" }}
          >
            <textarea
              ref={textareaRef}
              value={input}
              onChange={(e) => {
                ditado.cancelar();
                setInput(e.target.value);
              }}
              onKeyDown={handleKeyDown}
              placeholder={ditado.ouvindo ? "Pode falar…" : "Pergunte ao Maestro... (Enter para enviar, Shift+Enter para nova linha)"}
              rows={1}
              className="flex-1 bg-transparent text-sm resize-none focus:outline-none py-1 px-1 min-h-[32px] max-h-[120px]"
              style={{ lineHeight: "1.5", color: "var(--text-body)" }}
            />
            {ditado.suportado && (
              <button
                type="button"
                onClick={() => (ditado.ouvindo ? ditado.parar() : ditado.iniciar(input))}
                disabled={streaming}
                aria-pressed={ditado.ouvindo}
                aria-label={ditado.ouvindo ? "Parar o ditado" : "Ditar a pergunta"}
                title={ditado.ouvindo ? "Parar o ditado" : "Ditar a pergunta"}
                className={`w-8 h-8 rounded-lg flex items-center justify-center transition-all disabled:opacity-40 ${ditado.ouvindo ? "animate-pulse" : ""}`}
                style={{
                  background: ditado.ouvindo ? "var(--negative)" : "transparent",
                  color: ditado.ouvindo ? "var(--bg-card)" : "var(--text-body)",
                }}
              >
                <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 15a3 3 0 003-3V6a3 3 0 10-6 0v6a3 3 0 003 3zM19 11v1a7 7 0 01-14 0v-1M12 19v3" />
                </svg>
              </button>
            )}
            <button
              onClick={() => sendMessage(input)}
              aria-label="Enviar"
              disabled={!input.trim() || streaming}
              className="w-8 h-8 rounded-lg flex items-center justify-center transition-all disabled:opacity-40"
              style={{ background: "var(--accent)" }}
            >
              <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" style={{ color: "var(--bg-card)" }}>
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M5 12h14M12 5l7 7-7 7" />
              </svg>
            </button>
          </div>
          {(ditado.ouvindo || ditado.erro) && (
            <p role="status" className="text-xs mt-1.5 text-center" style={{ color: ditado.erro ? "var(--negative)" : "var(--text-body)" }}>
              {ditado.erro ?? "Ouvindo… toque no microfone para parar. O texto só vai quando você enviar. A voz é transcrita pelo navegador (no Chrome, pelo Google)."}
            </p>
          )}
          <p className="text-[10px] mt-1.5 text-center" style={{ color: "var(--text-faint)" }}>
            Instrumento de gestão pessoal — não é consultoria CVM regulamentada.
          </p>
        </div>
      </div>
    </div>
  );
}
