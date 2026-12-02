/**
 * Plano da call (regra pela distância) e lembretes no privado (22/10/2026).
 * Espelha `backend/app/schemas/lembrete_privado.py`.
 */
import type { Funil } from "@/types/macro";

export type TipoLembrete = "vespera" | "dia";

export type EstadoLembrete =
  | "pendente"
  | "aguardando_entrada"
  | "enviando"
  | "enviado"
  | "simulado"
  | "pulado"
  | "cancelado"
  | "falhou";

export interface PlanoPreviewPayload {
  data_hora: string;
  funil: Funil;
  /** Só pra simular outro relógio. Vazio = agora de verdade. */
  agora?: string | null;
}

export interface MacroPlano {
  macro_catalogo_id: string;
  posicao: number;
  nome: string;
  previsto_para: string | null;
  /** Horário é estimativa "se o lead entrar agora": recalculado na entrada. */
  depende_da_entrada: boolean;
  incluida: boolean;
  motivo: string;
}

export interface LembretePlano {
  tipo: TipoLembrete;
  previsto_para: string | null;
  vai_enviar: boolean;
  motivo: string;
  /** Texto padrão do lembrete, com {nome} e {hora}. */
  modelo?: string;
}

export interface PlanoPreview {
  macros: MacroPlano[];
  lembretes: LembretePlano[];
  avisos: string[];
}

export interface LembretePrivado {
  id: string;
  call_id: string;
  tipo: TipoLembrete;
  previsto_para: string | null;
  estado: EstadoLembrete;
  motivo: string | null;
  tentativas: number;
  /** O que saiu, ou o que sairia agora (nome e hora atuais da call). */
  texto: string;
  /** Texto cru pra editar ({nome} e {hora}): o próprio da call ou o padrão. */
  modelo?: string;
  modelo_padrao?: string;
  /** true quando esta call tem texto próprio neste lembrete. */
  texto_proprio?: boolean;
  enviado_em: string | null;
  criado_em: string | null;
  atualizado_em: string | null;
}

export interface EstadoLembretes {
  ativo: boolean;
  modo_teste: boolean;
  freio: { ligado: boolean; desde: string | null; motivo: string | null };
  enviados_hoje: number;
  teto_dia: number;
}

export const TIPO_LEMBRETE_LABEL: Record<TipoLembrete, string> = {
  vespera: "Véspera",
  dia: "Dia da call",
};

export const ESTADO_LEMBRETE_LABEL: Record<EstadoLembrete, string> = {
  pendente: "Programado",
  aguardando_entrada: "Esperando o lead entrar no grupo",
  enviando: "Enviando",
  enviado: "Enviado",
  simulado: "Simulado (modo teste)",
  pulado: "Não sai",
  cancelado: "Cancelado",
  falhou: "Falhou",
};

/** Estados que ainda podem sair (o backend só deixa cancelar estes). */
export const ESTADOS_LEMBRETE_ABERTOS: ReadonlySet<EstadoLembrete> = new Set([
  "pendente",
  "aguardando_entrada",
]);

/** Estados que o backend refaz quando a data da call muda (o resto é histórico). */
export const ESTADOS_LEMBRETE_REFAZIVEIS: ReadonlySet<EstadoLembrete> = new Set([
  "pendente",
  "aguardando_entrada",
  "pulado",
]);
