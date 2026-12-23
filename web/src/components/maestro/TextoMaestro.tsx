"use client";

import { memo } from "react";
import ReactMarkdown, { type Components, type Options } from "react-markdown";
import remarkGfm from "remark-gfm";
import { textoSemReais, useValoresOcultos } from "@/lib/valores";

// A resposta do Maestro vem em Markdown. HTML embutido no texto não é
// interpretado (padrão do react-markdown), e só links http(s) funcionam.
const PARTES: Components = {
  h1: ({ children }) => <h3>{children}</h3>,
  h2: ({ children }) => <h3>{children}</h3>,
  h3: ({ children }) => <h3>{children}</h3>,
  h4: ({ children }) => <h4>{children}</h4>,
  a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
  table: ({ children }) => <div className="tabela"><table>{children}</table></div>,
  img: () => null, // imagem de fora revelaria a terceiros que a conversa foi aberta
};

// "~2,7x" quer dizer "cerca de"; só ~~dois~~ riscam o texto
const PLUGINS: Options["remarkPlugins"] = [[remarkGfm, { singleTilde: false }]];

function TextoMaestro({ texto }: { texto: string }) {
  useValoresOcultos(); // redesenha quando o olho muda
  return (
    <div className="texto-maestro">
      <ReactMarkdown remarkPlugins={PLUGINS} components={PARTES}>{textoSemReais(texto)}</ReactMarkdown>
    </div>
  );
}

export default memo(TextoMaestro);
