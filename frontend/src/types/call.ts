import type { Funil } from "@/types/macro";
import type { Closer } from "@/types/closer";

export type EstadoCall =
  | "cadastrada"
  | "grupo_criando"
  | "grupo_criado"
  | "em_cadencia"
  | "confirmada"
  | "ambigua"
  | "sem_resposta"
  | "call_realizada"
  | "no_show"
  | "cancelada";

export interface Lead {
  id: string;
  nome: string;
  numero_whatsapp: string;
  observacao: string | null;
  arquivado_em: string | null;
  created_at: string;
  updated_at: string;
}

export interface LeadBusca {
  id: string;
  nome: string;
  numero_whatsapp: string;
}

export type MetodoEntrada = "add_direto" | "link_individual" | "nao_entrou" | null;

export interface Grupo {
  id: string;
  group_jid: string | null;
  nome_grupo: string;
  link_convite_grupo: string | null;
  metodo_entrada: MetodoEntrada;
  origem: "criado_nous" | "adotado";
  tentativas_convite: number;
  entrou_em: string | null;
  criado_em_wpp: string | null;
  created_at: string;
}

export interface MacroSelecionada {
  id: string;
  macro_catalogo_id: string;
  codigo: string;
  titulo: string;
  fase: string;
  posicao_snapshot: number;
  previsto_para_estimado: string | null;
  /** O gestor ja mandou essa macro pelo celular antes de cadastrar a call. */
  ja_enviada_manual: boolean;
  /** "relativa" = o horário acompanha a call quando ela for adiada. */
  ancora: "relativa" | "absoluta";
  offset_minutos: number | null;
}

// ── Edição de call agendada ───────────────────────────────────────────────

/** O que vai acontecer com cada mensagem se a edição for salva. */
export type AcaoPlano =
  | "ja_saiu"
  | "encerrada"
  | "intocada"
  | "reprogramada"
  | "texto_atualizado"
  | "nova"
  | "cancelada_agora"
  | "registro_manual"
  | "nao_cabe";

export interface ItemPlano {
  macro_catalogo_id: string;
  macro_agendada_id: string | null;
  titulo: string;
  fase: string;
  posicao: number;
  estado_atual: string | null;
  acao: AcaoPlano;
  horario_antes: string | null;
  horario_depois: string | null;
  texto_antes: string | null;
  texto_depois: string | null;
  motivo: string;
}

export interface MudancaCampo {
  campo: string;
  rotulo: string;
  antes: string | null;
  depois: string | null;
}

export interface AvisoPlano {
  codigo: string;
  mensagem: string;
  exige_confirmacao: boolean;
}

export interface PlanoEdicao {
  pode_salvar: boolean;
  tem_efeito: boolean;
  resumo: string;
  bloqueios: string[];
  avisos: AvisoPlano[];
  campos: MudancaCampo[];
  macros: ItemPlano[];
  plano_token: string;
}

export interface MacroSelecionadaEditPayload {
  macro_catalogo_id: string;
  previsto_para?: string | null;
  ja_enviada_manual?: boolean;
  ancora?: "relativa" | "absoluta";
}

export interface CallEditPayload {
  lead?: { nome?: string; numero_whatsapp?: string };
  closer_id?: string;
  data_hora?: string;
  funil?: Funil;
  funil_texto_livre?: string | null;
  contexto?: string;
  link_call?: string | null;
  observacao?: string | null;
  nome_grupo?: string | null;
  macros_selecionadas?: MacroSelecionadaEditPayload[];
}

export interface CallEditAplicarPayload extends CallEditPayload {
  plano_token: string;
  avisos_confirmados?: string[];
  motivo?: string;
  origem?: "ui" | "mnemosine" | "api";
  /** Religa os envios (se pausados) junto com a edição. */
  retomar_envios?: boolean;
}

export interface CallEditResultado {
  call: Call;
  plano: PlanoEdicao;
  aplicado: Record<string, number>;
}

export interface MacroSugerida {
  macro_catalogo_id: string;
  codigo: string;
  titulo: string;
  fase: string;
  posicao: number;
  template: string;
  previsto_para_estimado: string | null;
  sugerido_ativo: boolean;
  motivo_sugestao: string;
}

export type JanelaTemporal = "5+_dias" | "2-4_dias" | "1_dia" | "mesmo_dia" | "passado";

/** Como o lead compareceu, quando a presenca e confirmada manualmente.
 *  null nas calls antigas (marcadas antes deste campo existir). */
export type TipoComparecimento = "primeira" | "remarcacao" | null;

export interface MacrosSugeridasResposta {
  janela_temporal: JanelaTemporal;
  aviso: string;
  macros: MacroSugerida[];
}

export interface Call {
  id: string;
  lead: Lead;
  closer: Closer | null;
  data_hora: string;
  funil: Funil;
  funil_texto_livre: string | null;
  contexto: string;
  link_call: string | null;
  nome_grupo: string | null;
  foto_grupo_path: string | null;
  estado: EstadoCall;
  tipo_comparecimento: TipoComparecimento;
  grupo: Grupo | null;
  erro_criacao_grupo: string | null;
  envios_pausados_em: string | null;
  agente_desativado_em: string | null;
  macros_selecionadas: MacroSelecionada[];
  /** 'nous' = fluxo normal; 'retroativo' = call passada só pra histórico/métricas. */
  origem_registro: "nous" | "retroativo";
  realizada_em: string | null;
  no_show_em: string | null;
  created_at: string;
  updated_at: string;
}

export interface MacroSelecionadaInput {
  macro_catalogo_id: string;
  previsto_para: string | null;
  /** Já mandei essa manualmente: entra só no histórico, nunca é reenviada. */
  ja_enviada_manual?: boolean;
  /** Texto próprio desta call pra esta macro. Vazio = texto do funil. */
  texto_personalizado?: string | null;
}

export interface CallPayload {
  lead: {
    nome: string;
    numero_whatsapp: string;
  };
  closer_id: string;
  data_hora: string;
  funil: Funil;
  funil_texto_livre?: string | null;
  contexto: string;
  link_call?: string | null;
  observacao?: string | null;
  nome_grupo?: string | null;
  foto_grupo_path?: string | null;
  macros_selecionadas?: MacroSelecionadaInput[] | null;
  /** Texto próprio dos lembretes no privado desta call. Vazio = padrão. */
  lembrete_vespera_texto?: string | null;
  lembrete_dia_texto?: string | null;
  /** Link de convite de um grupo ja criado na mao. Se vier, o Nous adota o grupo
   *  em vez de criar um novo. */
  grupo_existente_link?: string | null;
  /** JID de um grupo que o chip JA participa (escolhido no picker). Alternativa
   *  ao link — mutuamente exclusivos. */
  grupo_existente_jid?: string | null;
  grupo_existente_nome?: string | null;
}

/** Registro retroativo: call que já aconteceu, só pra histórico/métricas. */
export interface CallRetroativaPayload {
  lead: {
    nome: string;
    numero_whatsapp: string;
  };
  closer_id?: string | null;
  data_hora: string;
  funil: Funil;
  funil_texto_livre?: string | null;
  contexto?: string | null;
  observacao?: string | null;
  resultado: "realizada_primeira" | "realizada_remarcacao" | "no_show";
}

export type EstadoMacroAgendada =
  | "pendente"
  | "enviada"
  | "falhou"
  | "descartada"
  | "cancelada"
  | "aguardando_decisao_humana"
  | "enviada_manual";

export interface MacroAgendada {
  id: string;
  macro_catalogo_id: string;
  titulo: string;
  fase: string;
  texto_renderizado: string;
  previsto_para: string;
  estado: EstadoMacroAgendada;
  enviado_em: string | null;
  tentativas_envio: number;
  erro_ultimo_envio: string | null;
  /** O robô cortou por causa da data da call (não foi você). Remarcar traz de volta. */
  corte_automatico?: boolean;
}

export interface MacroPulada {
  macro_catalogo_id: string;
  titulo: string;
  motivo: string;
}

export interface RelatorioGeracao {
  call_id: string;
  geradas: number;
  puladas: MacroPulada[];
  ja_existiam: boolean;
  erro: string | null;
}

export type EstadoAgenteCall =
  | "ativo"
  | "desativado_por_call"
  | "desativado_global"
  | "shadow_mode"
  | "envios_pausados";

export type EstadoReagendamento = "ativo" | "inativo" | "em_andamento";

export interface StatusMensagens {
  pendentes: number;
  proxima_em: string | null;
  proxima_titulo: string | null;
  aguardando_entrada_grupo: boolean;
  pausada: boolean;
  resumo: string;
}

export interface StatusAgente {
  estado: EstadoAgenteCall;
  resumo: string;
}

export interface StatusReagendamento {
  estado: EstadoReagendamento;
  resumo: string;
  quando_pode_disparar: string | null;
  tentativas_total: number;
  tentativas_enviadas: number;
}

export interface StatusEnvios {
  mensagens: StatusMensagens;
  agente: StatusAgente;
  reagendamento: StatusReagendamento;
}

export const ESTADO_LABEL: Record<EstadoCall, string> = {
  cadastrada: "Cadastrada",
  grupo_criando: "Criando grupo",
  grupo_criado: "Grupo criado",
  em_cadencia: "Em cadência",
  confirmada: "Confirmada",
  ambigua: "Resposta ambígua",
  sem_resposta: "Sem resposta",
  call_realizada: "Realizada",
  no_show: "No-show",
  cancelada: "Cancelada",
};

export const TIPO_COMPARECIMENTO_LABEL: Record<"primeira" | "remarcacao", string> = {
  primeira: "Compareceu de primeira",
  remarcacao: "Compareceu na remarcação",
};

export const ESTADO_BADGE: Record<EstadoCall, string> = {
  cadastrada: "bg-ink-800 text-ink-300",
  grupo_criando: "bg-blue-500/15 text-blue-300",
  grupo_criado: "bg-blue-500/15 text-blue-300",
  em_cadencia: "bg-purple-500/15 text-purple-300",
  confirmada: "bg-emerald-500/15 text-emerald-300",
  ambigua: "bg-yellow-500/15 text-yellow-300",
  sem_resposta: "bg-orange-500/15 text-orange-300",
  call_realizada: "bg-emerald-500/15 text-emerald-300",
  no_show: "bg-danger/15 text-danger",
  cancelada: "bg-ink-800 text-ink-400",
};
