import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { FUNIS } from "@/types/macro";

/**
 * Lista viva de funis. Desde a migration 034 os funis vêm do servidor (dá pra
 * criar funil novo na tela de Macros). FUNIS é só o ponto de partida enquanto
 * a resposta não chega. Fonte única: todas as telas leem daqui.
 */
export interface OpcaoFunil {
  value: string;
  label: string;
}

let cache: OpcaoFunil[] = FUNIS;
let carregado = false;
let emCurso: Promise<void> | null = null;
const ouvintes = new Set<(l: OpcaoFunil[]) => void>();

export function recarregarFunis(): Promise<void> {
  if (!emCurso) {
    emCurso = api
      .listarFunisConfig()
      .then((lista) => {
        if (lista.length > 0) {
          cache = lista.map((f) => ({ value: f.funil, label: f.nome }));
          carregado = true;
          ouvintes.forEach((o) => o(cache));
        }
      })
      .catch(() => {
        /* fica com a lista que já tem; a tela de Macros mostra o erro dela */
      })
      .finally(() => {
        emCurso = null;
      });
  }
  return emCurso;
}

export function useFunis(): OpcaoFunil[] {
  const [lista, setLista] = useState(cache);
  useEffect(() => {
    ouvintes.add(setLista);
    setLista(cache);
    if (!carregado) void recarregarFunis();
    return () => {
      ouvintes.delete(setLista);
    };
  }, []);
  return lista;
}

export function rotuloFunil(value: string): string {
  return cache.find((f) => f.value === value)?.label ?? value;
}
