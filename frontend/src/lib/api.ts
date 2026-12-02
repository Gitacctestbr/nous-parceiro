import type { Macro, MacroPayload } from "@/types/macro";
import type {
  Call,
  CallEditAplicarPayload,
  CallEditPayload,
  CallEditResultado,
  CallPayload,
  CallRetroativaPayload,
  Lead,
  LeadBusca,
  MacroAgendada,
  MacrosSugeridasResposta,
  PlanoEdicao,
  RelatorioGeracao,
  StatusEnvios,
} from "@/types/call";
import type { GruposDoChipResposta, MetricasResumo } from "@/types/metricas";
import type {
  EstadoLembretes,
  LembretePrivado,
  PlanoPreview,
  PlanoPreviewPayload,
  TipoLembrete,
} from "@/types/lembrete";
import type { Closer, CloserPayload } from "@/types/closer";
import type { FunilConfig, FunilConfigPayload, FunilNovoPayload } from "@/types/funilConfig";
import type {
  AgenteStatus,
  Alerta,
  MensagemTimeline,
  TentativaRemarcacao,
} from "@/types/alerta";

const BASE = import.meta.env.VITE_API_URL ?? "/api";

/**
 * Transforma o `detail` do FastAPI em frase legível.
 *
 * Erro de validação de corpo (422) vem como lista de objetos que INCLUI o campo
 * `input`, ou seja, o payload inteiro. Jogar isso na tela com JSON.stringify
 * despejava a call inteira em cima do usuário, que é leigo. Aqui sobra só a
 * mensagem e qual campo a causou.
 */
function mensagemDeErro(detail: unknown, status?: number): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const partes = detail
      .map((d) => {
        if (typeof d === "string") return d;
        const msg = (d as { msg?: string })?.msg;
        if (!msg) return null;
        const loc = (d as { loc?: (string | number)[] })?.loc;
        const campo = Array.isArray(loc)
          ? loc.filter((p) => p !== "body" && typeof p === "string").join(" · ")
          : "";
        return campo ? `${campo}: ${msg}` : msg;
      })
      .filter(Boolean);
    if (partes.length) return partes.join(" · ");
  }
  // Erro sem corpo legível (502 do proxy num deploy, 500 cru). Em HTTP/2 o
  // statusText vem vazio: sem esta frase o erro virava "" e a tela não mostrava
  // nada, o botão só parava de girar (16/11/2026).
  if (status && status >= 500) {
    return "O servidor não respondeu direito agora. Se você estava salvando algo, confira se salvou antes de tentar de novo.";
  }
  return "Não consegui completar a ação. Tente de novo.";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`${BASE}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...init,
    });
  } catch {
    // Rede caiu ou o servidor está fora: o navegador joga "Failed to fetch".
    throw new ApiError(0, "Sem conexão com o servidor. Se você estava salvando algo, confira se salvou antes de tentar de novo.");
  }
  if (!r.ok) {
    let detail: unknown = "";
    try {
      const body = await r.json();
      detail = body.detail ?? body;
    } catch {
      // corpo não é JSON: cai na frase padrão pelo status
    }
    throw new ApiError(r.status, mensagemDeErro(detail, r.status));
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export const api = {
  listarMacros(params?: { funil?: string; fase?: string; ativo?: boolean }) {
    const q = new URLSearchParams();
    if (params?.funil) q.set("funil", params.funil);
    if (params?.fase) q.set("fase", params.fase);
    if (params?.ativo !== undefined) q.set("ativo", String(params.ativo));
    const qs = q.toString();
    return request<Macro[]>(`/macros${qs ? `?${qs}` : ""}`);
  },
  criarMacro(payload: MacroPayload) {
    return request<Macro>("/macros", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  editarMacro(id: string, payload: MacroPayload) {
    return request<Macro>(`/macros/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },
  arquivarMacro(id: string) {
    return request<Macro>(`/macros/${id}/arquivar`, { method: "PATCH" });
  },
  reativarMacro(id: string) {
    return request<Macro>(`/macros/${id}/reativar`, { method: "PATCH" });
  },
  reordenarMacros(funil: string, itens: { id: string; posicao: number }[]) {
    return request<Macro[]>(`/macros/reordenar`, {
      method: "PATCH",
      body: JSON.stringify({ funil, itens }),
    });
  },

  // ----- Leads -----
  buscarLeads(busca: string, limite = 10) {
    const q = new URLSearchParams({ busca, limite: String(limite) });
    return request<LeadBusca[]>(`/leads?${q.toString()}`);
  },
  leadPorNumero(numero: string) {
    return request<Lead | null>(`/leads/por-numero/${encodeURIComponent(numero)}`);
  },
  editarLead(id: string, payload: { nome?: string; numero_whatsapp?: string }) {
    return request<Lead>(`/leads/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  // ----- Closers -----
  listarClosers(busca = "", limite = 20) {
    const q = new URLSearchParams({ busca, limite: String(limite) });
    return request<Closer[]>(`/closers?${q.toString()}`);
  },
  criarCloser(payload: CloserPayload) {
    return request<Closer>("/closers", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  arquivarCloser(id: string) {
    return request<Closer>(`/closers/${id}/arquivar`, { method: "PATCH" });
  },

  // ----- Calls -----
  listarCalls(params?: { estado?: string; futuras?: boolean }) {
    const q = new URLSearchParams();
    if (params?.estado) q.set("estado", params.estado);
    if (params?.futuras !== undefined) q.set("futuras", String(params.futuras));
    const qs = q.toString();
    return request<Call[]>(`/calls${qs ? `?${qs}` : ""}`);
  },
  detalharCall(id: string) {
    return request<Call>(`/calls/${id}`);
  },
  criarCall(payload: CallPayload) {
    return request<Call>("/calls", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  acionarCriarGrupo(id: string) {
    return request<Call>(`/calls/${id}/criar-grupo`, { method: "POST" });
  },
  acionarRefazerEntrada(id: string) {
    return request<Call>(`/calls/${id}/refazer-entrada`, { method: "POST" });
  },
  /** Adota grupo existente: por link de convite OU por JID escolhido no picker. */
  acionarConectarGrupo(
    id: string,
    escolha: { link: string } | { group_jid: string; nome?: string | null },
  ) {
    return request<Call>(`/calls/${id}/conectar-grupo`, {
      method: "POST",
      body: JSON.stringify(escolha),
    });
  },
  /** Registra call que JA aconteceu (só histórico/métricas, nada dispara). */
  criarCallRetroativa(payload: CallRetroativaPayload) {
    return request<Call>("/calls/retroativa", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  /**
   * Mostra o que VAI acontecer se a edição for salva. Não escreve nada.
   * O `plano_token` da resposta é obrigatório no salvar: é ele que garante
   * que o que foi gravado é exatamente o que apareceu na tela.
   */
  previaEdicaoCall(id: string, payload: CallEditPayload) {
    return request<PlanoEdicao>(`/calls/${id}/edicao/preview`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  /** Aplica uma edição já conferida na prévia. */
  editarCall(id: string, payload: CallEditAplicarPayload) {
    return request<CallEditResultado>(`/calls/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },
  /** Cancela UMA macro pendente (não sai mais). Só estado=pendente. */
  cancelarMacroAgendada(callId: string, macroAgendadaId: string) {
    return request<MacroAgendada>(
      `/calls/${callId}/macros-agendadas/${macroAgendadaId}/cancelar`,
      { method: "PATCH" },
    );
  },
  /** KPIs comerciais do período [de, ate) por data da call. Sem params = tudo. */
  metricasResumo(deIso?: string | null, ateIso?: string | null) {
    const q = new URLSearchParams();
    if (deIso) q.set("de", deIso);
    if (ateIso) q.set("ate", ateIso);
    const qs = q.toString();
    return request<MetricasResumo>(`/metricas/resumo${qs ? `?${qs}` : ""}`);
  },
  excluirCall(id: string) {
    return request<void>(`/calls/${id}`, { method: "DELETE" });
  },
  async uploadFotoGrupo(file: File): Promise<{ path: string; tamanho_bytes: number; content_type: string; nome_original: string }> {
    const fd = new FormData();
    fd.append("file", file);
    let r: Response;
    try {
      r = await fetch(`${BASE}/calls/upload-foto-grupo`, { method: "POST", body: fd });
    } catch {
      throw new ApiError(0, "Sem conexão com o servidor. A foto não foi enviada, tente de novo.");
    }
    if (!r.ok) {
      let detail: unknown = "";
      try { const b = await r.json(); detail = b.detail ?? b; } catch {}
      throw new ApiError(r.status, mensagemDeErro(detail, r.status));
    }
    return r.json();
  },
  listarMacrosAgendadas(callId: string) {
    return request<MacroAgendada[]>(`/calls/${callId}/macros-agendadas`);
  },
  gerarMacros(callId: string, resetPendentes = false) {
    const q = resetPendentes ? "?reset_pendentes=true" : "";
    return request<RelatorioGeracao>(`/calls/${callId}/gerar-macros${q}`, { method: "POST" });
  },
  editarMacroAgendada(
    callId: string,
    macroAgendadaId: string,
    patch: { previsto_para?: string; texto_renderizado?: string },
  ) {
    return request<MacroAgendada>(
      `/calls/${callId}/macros-agendadas/${macroAgendadaId}`,
      { method: "PATCH", body: JSON.stringify(patch) },
    );
  },
  marcarRealizada(id: string, tipoComparecimento: "primeira" | "remarcacao") {
    return request<Call>(`/calls/${id}/marcar-realizada`, {
      method: "PATCH",
      body: JSON.stringify({ tipo_comparecimento: tipoComparecimento }),
    });
  },
  marcarNaoCompareceu(id: string) {
    return request<Call>(`/calls/${id}/marcar-nao-compareceu`, { method: "PATCH" });
  },
  pausarEnvios(id: string) {
    return request<Call>(`/calls/${id}/pausar-envios`, { method: "PATCH" });
  },
  retomarEnvios(id: string) {
    return request<Call>(`/calls/${id}/retomar-envios`, { method: "PATCH" });
  },
  desligarAgente(id: string) {
    return request<Call>(`/calls/${id}/desligar-agente`, { method: "PATCH" });
  },
  religarAgente(id: string) {
    return request<Call>(`/calls/${id}/religar-agente`, { method: "PATCH" });
  },
  statusEnvios(id: string) {
    return request<StatusEnvios>(`/calls/${id}/status-envios`);
  },
  listarMensagensDaCall(callId: string) {
    return request<MensagemTimeline[]>(`/calls/${callId}/mensagens`);
  },
  listarTentativasRemarcacao(callId: string) {
    return request<TentativaRemarcacao[]>(`/calls/${callId}/tentativas-remarcacao`);
  },

  // ----- Alertas -----
  listarAlertas(params?: { resolvido?: boolean; lido?: boolean; tipo?: string; call_id?: string; limit?: number }) {
    const q = new URLSearchParams();
    if (params?.resolvido !== undefined) q.set("resolvido", String(params.resolvido));
    if (params?.lido !== undefined) q.set("lido", String(params.lido));
    if (params?.tipo) q.set("tipo", params.tipo);
    if (params?.call_id) q.set("call_id", params.call_id);
    if (params?.limit) q.set("limit", String(params.limit));
    const qs = q.toString();
    return request<Alerta[]>(`/alertas${qs ? `?${qs}` : ""}`);
  },
  marcarAlertaLido(id: string) {
    return request<Alerta>(`/alertas/${id}/marcar-lido`, { method: "PATCH" });
  },
  resolverAlerta(id: string) {
    return request<Alerta>(`/alertas/${id}/resolver`, { method: "PATCH" });
  },
  reabrirAlerta(id: string) {
    return request<Alerta>(`/alertas/${id}/reabrir`, { method: "PATCH" });
  },

  // ----- Agente -----
  agenteStatus() {
    return request<AgenteStatus>("/agente/status");
  },

  enviarMacroAgora(callId: string, macroAgendadaId: string) {
    return request<MacroAgendada>(
      `/calls/${callId}/macros-agendadas/${macroAgendadaId}/enviar-agora`,
      { method: "POST" },
    );
  },

  // ----- Funis Config -----
  listarFunisConfig() {
    return request<FunilConfig[]>("/funis-config");
  },
  criarFunil(payload: FunilNovoPayload) {
    return request<FunilConfig>("/funis-config", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  atualizarFunilConfig(funil: string, payload: FunilConfigPayload) {
    return request<FunilConfig>(`/funis-config/${funil}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },
  funilExigeLink(funil: string) {
    return request<{ exige_link: boolean }>(`/calls/funil-exige-link/${funil}`);
  },
  macrosSugeridas(funil: string, dataHoraIso: string) {
    const q = new URLSearchParams({ funil, data_hora: dataHoraIso });
    return request<MacrosSugeridasResposta>(`/calls/macros-sugeridas?${q.toString()}`);
  },
  /**
   * Plano de uma call NOVA pela regra da distância: macros com horário (ou o
   * motivo de ficar de fora) e os lembretes no privado. Só leitura. É a mesma
   * conta que o POST /api/calls faz pras macros mandadas sem horário.
   */
  planoPreview(payload: PlanoPreviewPayload) {
    return request<PlanoPreview>("/calls/plano-preview", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  // ----- Lembretes no privado (22/10/2026) -----
  // Nenhuma rota daqui manda WhatsApp: quem envia é o dispatcher do backend,
  // e só com LEMBRETE_PRIVADO_ATIVO ligado e fora do modo teste.
  listarLembretes(callId: string) {
    return request<LembretePrivado[]>(`/calls/${callId}/lembretes`);
  },
  /** Cancela UM lembrete que ainda não saiu (409 se já saiu). */
  cancelarLembrete(callId: string, tipo: TipoLembrete) {
    return request<LembretePrivado>(`/calls/${callId}/lembretes/${tipo}/cancelar`, {
      method: "POST",
    });
  },
  editarTextoLembrete(callId: string, tipo: TipoLembrete, texto: string | null) {
    return request<LembretePrivado>(`/calls/${callId}/lembretes/${tipo}/texto`, {
      method: "PUT",
      body: JSON.stringify({ texto }),
    });
  },
  estadoLembretes() {
    return request<EstadoLembretes>("/lembretes/estado");
  },
  /** Solta o freio dos privados (ele só solta à mão). */
  soltarFreioLembretes() {
    return request<EstadoLembretes>("/lembretes/freio/soltar", { method: "POST" });
  },

  // ----- WhatsApp -----
  whatsappStatus() {
    return request<{
      state: "open" | "close" | "connecting" | "refused" | "desconhecido";
      conectado: boolean;
      mock: boolean;
      erro: string | null;
      detalhe: string | null;
      instancia: string | null;
      /** numero pareado (so digitos) quando conectado, senao null */
      numero: string | null;
      verificado_em: string;
      /** desde quando o monitor ve o chip fora (null = online) */
      offline_desde: string | null;
      restarts_hoje: number;
    }>("/whatsapp/status");
  },
  /** Lista os grupos que o chip participa (picker de grupo existente).
   *  `forcar` fura o cache do backend (varredura nova no WhatsApp, ~30 s). */
  whatsappGrupos(forcar = false) {
    return request<GruposDoChipResposta>(`/whatsapp/grupos${forcar ? "?forcar=1" : ""}`);
  },
  /** Gera QR (sem numero) ou pairing code (com numero) pra parear um WhatsApp. */
  whatsappConectar(numero?: string | null) {
    return request<{
      ja_conectado: boolean;
      qr_base64: string | null;
      qr_code: string | null;
      pairing_code: string | null;
      mock: boolean;
      erro: string | null;
      instancia: string | null;
    }>("/whatsapp/conectar", {
      method: "POST",
      body: JSON.stringify({ numero: numero ?? null }),
    });
  },
  /** Reinicia a instancia reusando a sessao salva (desliga-e-liga, sem QR). */
  whatsappReiniciar() {
    return request<{
      sucesso: boolean;
      mock: boolean;
      erro: string | null;
      detalhe: string | null;
      /** true quando o freio de cooldown/teto barrou o restart (nao e erro real) */
      throttled?: boolean;
    }>("/whatsapp/reiniciar", { method: "POST" });
  },
  /** Encerra a sessao atual (desconecta o numero) pra parear outro. */
  whatsappDesconectar() {
    return request<{ sucesso: boolean; mock: boolean; erro: string | null; detalhe: string | null }>(
      "/whatsapp/desconectar",
      { method: "POST" },
    );
  },
};
