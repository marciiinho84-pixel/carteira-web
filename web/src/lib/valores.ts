"use client";

import { useSyncExternalStore } from "react";

// Botão do olho: esconde os valores em reais no app inteiro. Percentuais,
// quantidades e gráficos ficam. A escolha é deste aparelho.
const CHAVE = "carteira_ocultar_valores";
const MASCARA = "R$\u00a0•••••"; // espaço que não quebra a linha
const ouvintes = new Set<() => void>();

// no servidor responde "escondido": nunca pisca um valor antes de ler a escolha
export function valoresOcultos(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return localStorage.getItem(CHAVE) === "1";
  } catch {
    return false;
  }
}

function assinar(aviso: () => void) {
  ouvintes.add(aviso);
  window.addEventListener("storage", aviso); // outra aba mudou
  return () => {
    ouvintes.delete(aviso);
    window.removeEventListener("storage", aviso);
  };
}

export function alternarValores() {
  try {
    localStorage.setItem(CHAVE, valoresOcultos() ? "0" : "1");
  } catch { /* navegador sem armazenamento: o botão não tem efeito */ }
  ouvintes.forEach((f) => f());
}

/** Toda tela que mostra reais chama isto, para redesenhar quando o olho muda. */
export function useValoresOcultos(): boolean {
  return useSyncExternalStore(assinar, valoresOcultos, () => true);
}

/** Para um valor já formatado: "R$ 1.234,56" vira "R$ •••••". */
export function mascarar(formatado: string): string {
  return valoresOcultos() ? MASCARA : formatado;
}

const NUM = String.raw`[-+−]?\d(?:[\d.,]*\d)?`;
const ESCALA = String.raw`(?:\s*(?:mil(?:h(?:ão|ões|oes))?|bilh(?:ão|ões|oes)|trilh(?:ão|ões|oes)|mi|bi|tri|k|M)(?![\p{L}]))?`;
const REAIS = new RegExp(
  String.raw`[-+−]?R\$\s*${NUM}${ESCALA}(?:\s*(?:a|e|até|–|-)\s*${NUM}${ESCALA}(?=\s*(?:[).,;:|*]|$)))?|${NUM}${ESCALA}(?:\s+de)?\s+reais(?![\p{L}])`,
  "gmu",
);

/** Tabela com "R$" no título da coluna traz as células só com o número. */
function mascararColunas(texto: string): string {
  let colunas: number[] = [];
  return texto.split("\n").map((linha, i, todas) => {
    if (!linha.trimStart().startsWith("|")) {
      colunas = [];
      return linha;
    }
    const celulas = linha.split("|");
    if (/^\s*\|[\s:|-]+$/.test(todas[i + 1] ?? "")) {
      colunas = celulas.flatMap((c, n) => (c.includes("R$") ? [n] : []));
      return linha;
    }
    return celulas.map((c, n) => (colunas.includes(n) && /\d/.test(c) && !c.includes("%") ? ` ${MASCARA} ` : c)).join("|");
  }).join("\n");
}

/** Para texto livre (Maestro, avisos, teses): troca só os trechos em reais. */
export function textoSemReais<T extends string | null | undefined>(texto: T): T {
  if (!texto || !valoresOcultos()) return texto;
  return mascararColunas(texto).replace(REAIS, MASCARA) as T;
}
