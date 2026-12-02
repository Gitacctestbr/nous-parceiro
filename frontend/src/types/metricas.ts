/** Payload do GET /api/metricas/resumo — os KPIs comerciais do período. */

export interface BreakdownFunil {
  funil: string;
  agendadas: number;
  realizadas: number;
  no_shows: number;
  decididas: number;
  /** 0-1; opcional porque backend anterior a 05/10/2026 nao manda. */
  show_rate?: number | null;
}

/** Um ponto da serie semanal (semana = segunda-feira em Brasilia, YYYY-MM-DD). */
export interface PontoSemanal {
  semana: string;
  agendadas: number;
  realizadas: number;
  no_shows: number;
  decididas: number;
}

export interface BreakdownCloser {
  closer: string;
  agendadas: number;
  realizadas: number;
  no_shows: number;
  decididas: number;
  /** 0-1; null quando nao ha call decidida (a UI mostra placeholder). */
  show_rate: number | null;
}

export interface MetricasResumo {
  periodo: { de: string | null; ate: string | null };
  agendadas: number;
  realizadas: number;
  /** Comparecimento final (inclui as recuperadas na remarcacao). */
  show_rate: number | null;
  /** Compareceu na 1a data. Com taxa_no_show soma 100%. Opcional: backend novo. */
  realizadas_primeira?: number;
  show_rate_primeira?: number | null;
  no_shows: number;
  taxa_no_show: number | null;
  recuperadas: number;
  taxa_recuperacao: number | null;
  taxa_entrada_grupo: number | null;
  futuras_7d: number;
  por_funil: BreakdownFunil[];
  por_closer: BreakdownCloser[];
  canceladas: number;
  decididas: number;
  tempo_medio_criacao_call_horas: number | null;
  /** Opcional: backend anterior a 05/10/2026 nao manda. */
  serie_semanal?: PontoSemanal[];
  gerado_em: string;
}

/** Um grupo que o chip participa (GET /api/whatsapp/grupos). */
export interface GrupoDoChip {
  group_jid: string;
  nome: string;
  participantes: number | null;
  foto_url: string | null;
}

export interface GruposDoChipResposta {
  grupos: GrupoDoChip[];
  mock: boolean;
  erro: string | null;
  detalhe: string | null;
}
