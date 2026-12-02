/** Identificador do funil. Texto livre desde a migration 034 (funis são cadastro). */
export type Funil = string;

export type Fase = "aquecimento" | "vespera" | "dia_call" | "anti_no_show" | "pos_call";

export interface Macro {
  id: string;
  codigo: string;
  titulo: string;
  template: string;
  funil: Funil;
  funil_texto_livre: string | null;
  fase: Fase;
  janela_min_dias: number | null;
  janela_max_dias: number | null;
  offset_horas_antes_call: number | null;
  posicao: number;
  ativo: boolean;
  versao: number;
  created_at: string;
  updated_at: string;
}

export interface MacroPayload {
  titulo: string;
  template: string;
  funil: Funil;
  funil_texto_livre?: string | null;
  fase: Fase;
  janela_min_dias?: number | null;
  janela_max_dias?: number | null;
  offset_horas_antes_call?: number | null;
}

/** Funis de fábrica: ponto de partida. A lista viva é `useFunis()` em lib/funis.ts. */
export const FUNIS: { value: Funil; label: string }[] = [
  { value: "outbound", label: "Outbound" },
  { value: "social_selling", label: "Social Selling" },
  { value: "recomendacao", label: "Recomendação" },
  { value: "indicacao", label: "Indicação" },
  { value: "mkt", label: "MKT" },
  { value: "outro", label: "Outro" },
];

export const FASES: { value: Fase; label: string; descricao: string }[] = [
  { value: "aquecimento", label: "Aquecimento", descricao: "Antes da véspera, prepara o lead" },
  { value: "vespera", label: "Véspera", descricao: "Dia anterior à call" },
  { value: "dia_call", label: "Dia da call", descricao: "No próprio dia, antes do horário" },
  { value: "anti_no_show", label: "Anti no-show", descricao: "Confirmação minutos antes" },
  { value: "pos_call", label: "Pós-call", descricao: "Após a reunião" },
];

export const LIMITE_POR_FUNIL = 15;
