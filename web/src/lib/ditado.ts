"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

// Ditado pelo reconhecimento de voz do próprio navegador: não usa chave nem
// gera gasto no app. O áudio é tratado pelo navegador (no Chrome, pelo Google);
// o app só recebe o texto pronto.

interface Alternativa { transcript: string }
interface Resultado { isFinal: boolean; [i: number]: Alternativa }
interface EventoResultado { results: { length: number; [i: number]: Resultado } }

interface Reconhecedor {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((e: EventoResultado) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
type ClasseReconhecedor = new () => Reconhecedor;

function classe(): ClasseReconhecedor | undefined {
  if (typeof window === "undefined") return undefined;
  const w = window as unknown as {
    SpeechRecognition?: ClasseReconhecedor;
    webkitSpeechRecognition?: ClasseReconhecedor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition;
}

const ERROS: Record<string, string> = {
  "not-allowed": "O microfone está bloqueado para este site. Libere nas permissões do navegador.",
  "service-not-allowed": "Este navegador não liberou o ditado. Use o microfone do teclado do celular ou o Chrome.",
  "audio-capture": "Nenhum microfone encontrado.",
  network: "O serviço de voz do navegador não respondeu. Tente de novo ou use o Chrome.",
  "language-not-supported": "Este navegador não faz ditado em português.",
};

const juntar = (a: string, b: string) => [a.trimEnd(), b.trim()].filter(Boolean).join(" ");

const semAssinatura = () => () => {};

export function useDitado(onTexto: (texto: string) => void) {
  const suportado = useSyncExternalStore(semAssinatura, () => !!classe(), () => false);
  const [ouvindo, setOuvindo] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const atual = useRef<Reconhecedor | null>(null);

  // Encerra e descarta o que ainda estiver chegando (envio, edição à mão, saída).
  const cancelar = useCallback(() => {
    const r = atual.current;
    atual.current = null;
    r?.abort();
    setOuvindo(false);
  }, []);

  // Encerra, mas aproveita a última frase, que chega depois do stop().
  const parar = useCallback(() => {
    atual.current?.stop();
    setOuvindo(false);
  }, []);

  const iniciar = useCallback(
    (textoInicial: string) => {
      const Classe = classe();
      if (!Classe) return;
      atual.current?.abort();
      setErro(null);

      const r = new Classe();
      r.lang = "pt-BR";
      r.interimResults = true;
      // No Android o modo contínuo repete frases; lá o ditado para na pausa.
      r.continuous = !/Android/i.test(navigator.userAgent);
      r.onresult = (e) => {
        if (atual.current !== r) return;
        let falado = "";
        for (let i = 0; i < e.results.length; i++) falado = juntar(falado, e.results[i][0].transcript);
        onTexto(juntar(textoInicial, falado));
      };
      r.onerror = (e) => {
        if (atual.current !== r || e.error === "aborted") return;
        setErro(e.error === "no-speech" ? "Não ouvi nada. Toque no microfone e fale." : (ERROS[e.error] ?? "O ditado falhou. Tente de novo."));
      };
      r.onend = () => {
        if (atual.current !== r) return;
        atual.current = null;
        setOuvindo(false);
      };
      atual.current = r;
      try {
        r.start();
        setOuvindo(true);
      } catch {
        atual.current = null;
        setErro("O ditado falhou. Tente de novo.");
      }
    },
    [onTexto]
  );

  useEffect(() => () => { atual.current?.abort(); atual.current = null; }, []);

  return { suportado, ouvindo, erro, iniciar, parar, cancelar };
}
