export type TipoAlerta =
  | "objecao"
  | "pediu_humano"
  | "midia_nao_texto"
  | "link_suspeito"
  | "cap_turnos"
  | "reagendamento_pediu_horario"
  | "no_show_marcado"
  | "lead_perdido"
  | "lead_confirmou"
  | "pre_call_sem_confirmacao"
  | "lead_nao_entrou_grupo"
  | "outro";

export interface Alerta {
  id: string;
  call_id: string | null;
  lead_nome: string | null;
  lead_numero: string | null;
  tipo: TipoAlerta;
  payload: Record<string, unknown> | null;
  mensagem_disparo_id: string | null;
  lido_em: string | null;
  resolvido_em: string | null;
  notificado_em: string | null;
  created_at: string;
}

export const ALERTA_LABEL: Record<TipoAlerta, string> = {
  objecao: "Objeção",
  pediu_humano: "Pediu humano",
  midia_nao_texto: "Mídia não-texto",
  link_suspeito: "Link suspeito",
  cap_turnos: "Cap de turnos",
  reagendamento_pediu_horario: "Reagendamento",
  no_show_marcado: "No-show marcado",
  lead_perdido: "Lead perdido",
  lead_confirmou: "Confirmou presença",
  pre_call_sem_confirmacao: "1h antes sem confirmação",
  lead_nao_entrou_grupo: "Não entrou no grupo em 24h",
  outro: "Outro",
};

/** Frase curta em PT-BR, leiga, sem jargão. Aparece no item da inbox. */
export const ALERTA_FRASE: Record<TipoAlerta, string> = {
  objecao: "Perguntou sobre preço, produto ou condições",
  pediu_humano: "Pediu falar com humano (ou desconfiou de bot)",
  midia_nao_texto: "Mandou áudio, imagem ou figurinha",
  link_suspeito: "Mandou um link estranho",
  cap_turnos: "Conversa empacou: precisa de você",
  reagendamento_pediu_horario: "Pediu pra remarcar a call",
  no_show_marcado: "Marcada como no-show: cadência de remarcação iniciada",
  lead_perdido: "Esgotou a cadência (6/6): lead perdido",
  lead_confirmou: "Confirmou presença na call",
  pre_call_sem_confirmacao: "1h antes da call e ainda não confirmou",
  lead_nao_entrou_grupo: "24h sem entrar no grupo: alerta disparado",
  outro: "Situação fora do padrão (ver detalhes)",
};

/** Icone visual por tipo, emoji simples pra leitura rápida. */
export const ALERTA_ICONE: Record<TipoAlerta, string> = {
  objecao: "💬",
  pediu_humano: "🙋",
  midia_nao_texto: "🎙️",
  link_suspeito: "🔗",
  cap_turnos: "⏳",
  reagendamento_pediu_horario: "📅",
  no_show_marcado: "❌",
  lead_perdido: "🪦",
  lead_confirmou: "✅",
  pre_call_sem_confirmacao: "⏰",
  lead_nao_entrou_grupo: "🚪",
  outro: "❓",
};

/**
 * Urgência por tipo:
 * - alta = ação humana obrigatória (cor laranja, topo)
 * - media = ação útil mas não bloqueante
 * - info = só informação (já foi tratado pelo sistema)
 */
export type UrgenciaAlerta = "alta" | "media" | "info";

export const ALERTA_URGENCIA: Record<TipoAlerta, UrgenciaAlerta> = {
  objecao: "alta",
  pediu_humano: "alta",
  midia_nao_texto: "alta",
  link_suspeito: "alta",
  cap_turnos: "alta",
  reagendamento_pediu_horario: "alta",
  pre_call_sem_confirmacao: "media",
  lead_nao_entrou_grupo: "media",
  no_show_marcado: "info",
  lead_perdido: "info",
  lead_confirmou: "info",
  outro: "media",
};

// ALERTA_BADGE (mapa de classes Tailwind por tipo) foi REMOVIDO no rebrand
// neon de 06/08/2026: a AlertasPage migrou pros chips da fundacao
// (.chip-ok/.chip-warn/.chip-danger) e o mapa ficou orfao, ainda carregando
// o laranja da identidade antiga.

export type OrigemMensagem = "lead" | "macro" | "sistema" | "agente" | "manual";
export type DirecaoMensagem = "inbound" | "outbound";
export type CanalMensagem = "grupo" | "individual";

export interface MensagemTimeline {
  id: string;
  direcao: DirecaoMensagem;
  canal: CanalMensagem;
  origem: OrigemMensagem;
  tipo_midia: string;
  texto: string | null;
  enviado_em_wpp: string | null;
  wa_message_id: string | null;
}

export type EstadoTentativaRemarcacao =
  | "pendente"
  | "enviada"
  | "respondida"
  | "cancelada"
  | "ultima_esgotada"
  | "pausada";

export interface TentativaRemarcacao {
  id: string;
  numero_tentativa: number;
  previsto_para: string | null;
  enviado_em: string | null;
  estado: EstadoTentativaRemarcacao;
  mensagem_id: string | null;
  erro_ultimo_envio: string | null;
}

export const TENTATIVA_LABEL: Record<EstadoTentativaRemarcacao, string> = {
  pendente: "Pendente",
  enviada: "Enviada",
  respondida: "Respondida",
  pausada: "Pausada",
  cancelada: "Cancelada",
  ultima_esgotada: "Lead perdido",
};

export const TENTATIVA_BADGE: Record<EstadoTentativaRemarcacao, string> = {
  pendente: "bg-blue-500/15 text-blue-300",
  enviada: "bg-emerald-500/15 text-emerald-300",
  respondida: "bg-purple-500/15 text-purple-300",
  pausada: "bg-yellow-500/15 text-yellow-300",
  cancelada: "bg-ink-700 text-ink-400",
  ultima_esgotada: "bg-danger/15 text-danger",
};

export interface AgenteStatus {
  autopilot_ativo: boolean;
  shadow_mode: boolean;
  cap_turnos: number;
}
