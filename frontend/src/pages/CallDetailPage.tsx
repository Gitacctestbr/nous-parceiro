import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Check,
  AlertTriangle,
  Ban,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock3,
  Inbox,
  Link2,
  Loader2,
  MessageCircle,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldAlert,
  Trash2,
  UserPlus,
  Users,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { Modal } from "@/components/Modal";
import { EditarLeadModal } from "@/components/EditarLeadModal";
import { EditarMacroModal } from "@/components/EditarMacroModal";
import GrupoPicker, { type GrupoEscolhido } from "@/components/GrupoPicker";
import { rotuloFunil } from "@/lib/funis";
import {
  ESTADO_LABEL,
  TIPO_COMPARECIMENTO_LABEL,
  type Call,
  type EstadoMacroAgendada,
  type MacroAgendada,
  type StatusEnvios,
} from "@/types/call";
import {
  ESTADO_LEMBRETE_LABEL,
  ESTADOS_LEMBRETE_ABERTOS,
  TIPO_LEMBRETE_LABEL,
  type EstadoLembrete,
  type EstadoLembretes,
  type LembretePrivado,
} from "@/types/lembrete";
import { formatarDiaHora } from "@/lib/formato";
import {
  TENTATIVA_LABEL,
  type EstadoTentativaRemarcacao,
  type MensagemTimeline,
  type OrigemMensagem,
  type TentativaRemarcacao,
} from "@/types/alerta";

function formatarDataHora(iso: string): string {
  return new Date(iso).toLocaleString("pt-BR", {
    weekday: "long",
    day: "2-digit",
    month: "long",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** dd/mm hh:mm, pra carimbos compactos (sempre em font-mono na UI). */
function fmtDataHoraCurta(iso: string): string {
  return new Date(iso).toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** dd/mm/aa hh:mm, quando o ano importa (horario programado de macro). */
function fmtDataHoraAno(iso: string): string {
  return new Date(iso).toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** created_at + 24 h do grupo: quando o backend alerta "lead não entrou no grupo". */
function prazoEntradaGrupo(createdAtIso: string): string {
  return new Date(new Date(createdAtIso).getTime() + 24 * 60 * 60 * 1000).toISOString();
}

// A tela abre antes da criacao/adocao em background gravar o estado. Nos
// primeiros 90 s, call 'cadastrada' sem grupo e sem erro ainda esta sendo
// processada: polling de 2 s e nada de "Tentar de novo" (criaria um 2o grupo).
const JANELA_PROCESSAMENTO_GRUPO_MS = 90_000;

function grupoEmProcessamento(c: Call, agora: number): boolean {
  if (c.estado === "grupo_criando") return true;
  return (
    !c.grupo &&
    c.estado === "cadastrada" &&
    !c.erro_criacao_grupo &&
    agora - new Date(c.created_at).getTime() < JANELA_PROCESSAMENTO_GRUPO_MS
  );
}

function formatarHorarioPrevisto(iso: string | null): string {
  if (!iso) return "sem horário definido";
  const d = new Date(iso);
  const dia = d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  const hora = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return `${dia} às ${hora}`;
}

const FASE_LABEL: Record<string, string> = {
  aquecimento: "Aquecimento",
  vespera: "Véspera",
  dia_call: "Dia da call",
  anti_no_show: "Anti-no-show",
  pos_call: "Pós-call",
};

const ESTADO_AGENDADA_LABEL: Record<EstadoMacroAgendada, string> = {
  pendente: "Pendente",
  enviada: "Enviada",
  falhou: "Falhou",
  descartada: "Descartada",
  cancelada: "Cancelada",
  aguardando_decisao_humana: "Aguardando você",
  enviada_manual: "Enviada manualmente",
};

// Chips de status no vocabulario MONO (mapa canonico do BRIEF-MONO.md):
// ok = enviada/respondida, violet = setup/pendente, warn = precisa de humano,
// danger = falha/perdida, mut = neutro/historico.
// enviada_manual: tom neutro — registro historico, nao acao do sistema.
const ESTADO_AGENDADA_COR: Record<EstadoMacroAgendada, string> = {
  pendente: "chip-violet",
  enviada: "chip-ok",
  falhou: "chip-danger",
  descartada: "chip-mut",
  cancelada: "chip-mut",
  aguardando_decisao_humana: "chip-warn",
  enviada_manual: "chip-mut",
};

// Cor do no da timeline (aplicada via style). MONO: ponto preto no que esta
// vivo, cor de status so onde e informacao (enviada, falhou, precisa de humano).
const ESTADO_AGENDADA_DOT: Record<EstadoMacroAgendada, string> = {
  pendente: "var(--ink)",
  enviada: "var(--ok)",
  falhou: "var(--danger)",
  descartada: "var(--text-3)",
  cancelada: "var(--text-3)",
  aguardando_decisao_humana: "var(--warn)",
  enviada_manual: "var(--text-3)",
};

// Chip do estado da call (mesmo mapa canonico da lista de calls).
const ESTADO_CALL_COR: Record<Call["estado"], string> = {
  cadastrada: "chip-mut",
  grupo_criando: "chip-violet",
  grupo_criado: "chip-violet",
  em_cadencia: "chip-violet",
  confirmada: "chip-ok",
  ambigua: "chip-warn",
  sem_resposta: "chip-warn",
  call_realizada: "chip-ok",
  no_show: "chip-danger",
  cancelada: "chip-mut",
};

// Mesmo mapa em formato de status pill (cabecalho da call, MONO).
const CHIP_PARA_PILL: Record<string, string> = {
  "chip-ok": "is-ok",
  "chip-warn": "is-warn",
  "chip-danger": "is-danger",
  "chip-violet": "is-ink",
  "chip-mut": "status-pill-muted",
};

const TENTATIVA_COR: Record<EstadoTentativaRemarcacao, string> = {
  pendente: "chip-mut",
  enviada: "chip-violet",
  respondida: "chip-ok",
  pausada: "chip-warn",
  cancelada: "chip-mut",
  ultima_esgotada: "chip-danger",
};

const TENTATIVA_DOT: Record<EstadoTentativaRemarcacao, string> = {
  pendente: "var(--text-3)",
  enviada: "var(--ink)",
  respondida: "var(--ok)",
  pausada: "var(--warn)",
  cancelada: "var(--text-3)",
  ultima_esgotada: "var(--danger)",
};

// Lembretes no privado, mesmo vocabulario MONO dos chips acima.
const LEMBRETE_COR: Record<EstadoLembrete, string> = {
  pendente: "chip-violet",
  aguardando_entrada: "chip-warn",
  enviando: "chip-violet",
  enviado: "chip-ok",
  simulado: "chip-mut",
  pulado: "chip-mut",
  cancelado: "chip-mut",
  falhou: "chip-danger",
};

const LEMBRETE_DOT: Record<EstadoLembrete, string> = {
  pendente: "var(--ink)",
  aguardando_entrada: "var(--warn)",
  enviando: "var(--ink)",
  enviado: "var(--ok)",
  simulado: "var(--text-3)",
  pulado: "var(--text-3)",
  cancelado: "var(--text-3)",
  falhou: "var(--danger)",
};

const ORIGEM_LABEL: Record<OrigemMensagem, string> = {
  lead: "Lead",
  macro: "Macro",
  agente: "Agente",
  sistema: "Sistema",
  manual: "Manual",
};

// Bolha por origem: lead a esquerda (branca com borda fina), lado Nous a
// direita (cinza claro aninhado, sem cor de marca no MONO).
const BOLHA_NOUS: CSSProperties = {
  background: "var(--bg-2)",
  border: "1px solid var(--border-2)",
  borderRadius: "var(--r-ctl)",
  color: "var(--text-1)",
};
const ORIGEM_BOLHA: Record<OrigemMensagem, CSSProperties> = {
  lead: {
    background: "var(--card)",
    border: "1px solid var(--border-1)",
    borderRadius: "var(--r-ctl)",
    color: "var(--text-1)",
  },
  agente: BOLHA_NOUS,
  macro: BOLHA_NOUS,
  manual: BOLHA_NOUS,
  sistema: {
    background: "transparent",
    border: "1px solid var(--border-1)",
    borderRadius: "var(--r-ctl)",
    color: "var(--text-2)",
  },
};

// Estados pre-call: lead ainda nao resolvido. Aqui cabem as 3 opcoes
// (compareceu de primeira / na remarcacao / nao compareceu).
const ESTADOS_PRE_CALL_MARCAVEL: ReadonlyArray<Call["estado"]> = [
  "cadastrada",
  "grupo_criado",
  "em_cadencia",
  "confirmada",
  "ambigua",
  "sem_resposta",
];

type AcaoMarcacao = "primeira" | "remarcacao" | "nao_compareceu";

/** Cabecalho de secao no padrao schematic: numero + label-tech + regua glow. */
function SecaoTitulo({
  numero,
  titulo,
  direita,
}: {
  numero: string;
  titulo: string;
  direita?: ReactNode;
}) {
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="label-tech">
          {numero} · {titulo}
        </div>
        {direita}
      </div>
      <div className="hr-glow mb-4 mt-1.5" aria-hidden />
    </div>
  );
}

export function CallDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  // Recado de "salvou" vindo da tela de editar. Antes a edição só voltava pra
  // cá sem dizer nada, e não dava pra saber se tinha gravado (16/11/2026).
  const [avisoSalvo, setAvisoSalvo] = useState<string | null>(
    (location.state as { salvo?: string } | null)?.salvo ?? null,
  );
  useEffect(() => {
    // Limpa o recado do histórico: F5 ou voltar não repete a faixa verde.
    if ((location.state as { salvo?: string } | null)?.salvo) {
      navigate(location.pathname, { replace: true, state: null });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [call, setCall] = useState<Call | null>(null);
  const [editandoLead, setEditandoLead] = useState(false);
  // Erro de CARREGAMENTO INICIAL (call nao encontrada / backend fora):
  // tela cheia com "Tentar de novo". So o load inicial e o retry mexem nele.
  const [erroCarregamento, setErroCarregamento] = useState<string | null>(null);
  const [recarregando, setRecarregando] = useState(false);
  // Erro de ACAO (botoes): painel dismissivel no topo, a pagina continua viva.
  const [erroAcao, setErroAcao] = useState<string | null>(null);
  const erroAcaoRef = useRef<HTMLDivElement | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [modalConectar, setModalConectar] = useState(false);
  const [grupoConectar, setGrupoConectar] = useState<GrupoEscolhido | null>(null);
  const [erroConectar, setErroConectar] = useState<string | null>(null);
  const [conectando, setConectando] = useState(false);
  const [pickerCarregando, setPickerCarregando] = useState(false);
  const [excluindo, setExcluindo] = useState(false);
  const [agendadas, setAgendadas] = useState<MacroAgendada[] | null>(null);
  const [macroEdicao, setMacroEdicao] = useState<MacroAgendada | null>(null);
  const [textoExpandido, setTextoExpandido] = useState<Set<string>>(new Set());
  const [regerando, setRegerando] = useState(false);
  const [enviandoMacroId, setEnviandoMacroId] = useState<string | null>(null);
  const [cancelandoMacroId, setCancelandoMacroId] = useState<string | null>(null);
  const [mensagens, setMensagens] = useState<MensagemTimeline[] | null>(null);
  const [tentativas, setTentativas] = useState<TentativaRemarcacao[] | null>(null);
  const [acaoMarcacao, setAcaoMarcacao] = useState<AcaoMarcacao | null>(null);
  const [togglePausa, setTogglePausa] = useState(false);
  const [toggleAgente, setToggleAgente] = useState(false);
  const [statusEnvios, setStatusEnvios] = useState<StatusEnvios | null>(null);
  // Lembretes no privado (22/10/2026). O freio e GLOBAL (vale pra todas as calls).
  const [lembretes, setLembretes] = useState<LembretePrivado[] | null>(null);
  const [erroLembretes, setErroLembretes] = useState<string | null>(null);
  const [erroFila, setErroFila] = useState(false);
  const [erroConversa, setErroConversa] = useState(false);
  const [estadoLembretes, setEstadoLembretes] = useState<EstadoLembretes | null>(null);
  const [cancelandoLembrete, setCancelandoLembrete] = useState<string | null>(null);
  const [lembreteExpandido, setLembreteExpandido] = useState<Set<string>>(new Set());
  const [modalFreio, setModalFreio] = useState(false);
  const [soltandoFreio, setSoltandoFreio] = useState(false);
  const [erroFreio, setErroFreio] = useState<string | null>(null);
  const pollStatusRef = useRef<number | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const pollAgendadasRef = useRef<number | null>(null);
  const pollMensagensRef = useRef<number | null>(null);

  function registrarErroAcao(e: unknown) {
    setErroAcao(e instanceof Error ? e.message : String(e));
  }

  // Quando um erro de acao aparece, garante que o painel fique visivel.
  useEffect(() => {
    if (erroAcao) {
      erroAcaoRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [erroAcao]);

  async function carregar(silencioso = false) {
    if (!id) return;
    try {
      const c = await api.detalharCall(id);
      setCall(c);
      if (!silencioso) setErroCarregamento(null);
    } catch (e) {
      // Polling silencioso NUNCA mexe em erro nem pisca loading: senao o
      // refresh de 2s/15s apagaria um erro de acao que o usuario esta lendo.
      if (!silencioso) setErroCarregamento((e as Error).message);
      else console.error("erro no refresh silencioso da call:", e);
    }
  }

  async function carregarAgendadas() {
    if (!id) return;
    try {
      const lista = await api.listarMacrosAgendadas(id);
      setAgendadas(lista);
      setErroFila(false);
    } catch (e) {
      // Erro nao bloqueia a pagina; avisa no lugar do "carregando" eterno
      setErroFila(true);
      console.error("erro ao carregar macros agendadas:", e);
    }
  }

  async function carregarMensagens() {
    if (!id) return;
    try {
      const m = await api.listarMensagensDaCall(id);
      setMensagens(m);
      setErroConversa(false);
    } catch (e) {
      setErroConversa(true);
      console.error("erro ao carregar mensagens:", e);
    }
  }

  async function carregarTentativas() {
    if (!id) return;
    try {
      const t = await api.listarTentativasRemarcacao(id);
      setTentativas(t);
    } catch (e) {
      console.error("erro ao carregar tentativas de remarcacao:", e);
    }
  }

  async function carregarStatusEnvios() {
    if (!id) return;
    try {
      const s = await api.statusEnvios(id);
      setStatusEnvios(s);
    } catch (e) {
      console.error("erro ao carregar status de envios:", e);
    }
  }

  async function carregarLembretes() {
    if (!id) return;
    try {
      const ls = await api.listarLembretes(id);
      setLembretes(ls);
      setErroLembretes(null);
    } catch (e) {
      // so mostra erro se ainda nao tem nada na tela (o polling nao pisca)
      setErroLembretes((atual) => atual ?? (e instanceof Error ? e.message : String(e)));
      console.error("erro ao carregar lembretes no privado:", e);
    }
    try {
      setEstadoLembretes(await api.estadoLembretes());
    } catch (e) {
      console.error("erro ao carregar estado dos lembretes:", e);
    }
  }

  function toggleTextoLembrete(lembreteId: string) {
    setLembreteExpandido((prev) => {
      const novo = new Set(prev);
      if (novo.has(lembreteId)) novo.delete(lembreteId);
      else novo.add(lembreteId);
      return novo;
    });
  }

  /** Editor de texto do lembrete aberto. Chave = id do lembrete, valor = rascunho. */
  const [rascunhoLembrete, setRascunhoLembrete] = useState<Record<string, string>>({});
  const [salvandoTextoLembrete, setSalvandoTextoLembrete] = useState<string | null>(null);

  function fecharEditorLembrete(lembreteId: string) {
    setRascunhoLembrete((r) => {
      const { [lembreteId]: _fora, ...resto } = r;
      return resto;
    });
  }

  async function handleSalvarTextoLembrete(l: LembretePrivado) {
    if (!id) return;
    setSalvandoTextoLembrete(l.id);
    setErroAcao(null);
    try {
      await api.editarTextoLembrete(id, l.tipo, (rascunhoLembrete[l.id] ?? "").trim() || null);
      fecharEditorLembrete(l.id);
      await carregarLembretes();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setSalvandoTextoLembrete(null);
    }
  }

  async function handleCancelarLembrete(l: LembretePrivado) {
    if (!id) return;
    const qual = l.tipo === "vespera" ? "da véspera" : "do dia da call";
    const ok = window.confirm(
      `Cancelar o lembrete ${qual} no privado?\n\n` +
        "Ele NÃO vai sair pro lead. O registro fica no histórico como cancelado " +
        "e não volta sozinho, nem se a data da call mudar.",
    );
    if (!ok) return;
    setCancelandoLembrete(l.id);
    setErroAcao(null);
    try {
      await api.cancelarLembrete(id, l.tipo);
      await carregarLembretes();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setCancelandoLembrete(null);
    }
  }

  function fecharModalFreio() {
    if (soltandoFreio) return;
    setModalFreio(false);
    setErroFreio(null);
  }

  async function handleSoltarFreio() {
    setSoltandoFreio(true);
    setErroFreio(null);
    try {
      setEstadoLembretes(await api.soltarFreioLembretes());
      setModalFreio(false);
      await carregarLembretes();
    } catch (e) {
      // Erro fica DENTRO do modal, onde o usuario esta olhando
      setErroFreio(e instanceof Error ? e.message : String(e));
    } finally {
      setSoltandoFreio(false);
    }
  }

  async function handleRecarregarPagina() {
    setRecarregando(true);
    setErroCarregamento(null);
    await Promise.all([
      carregar(),
      carregarAgendadas(),
      carregarMensagens(),
      carregarTentativas(),
      carregarStatusEnvios(),
    ]);
    setRecarregando(false);
  }

  async function handleTogglePausa() {
    if (!id || !call) return;
    const pausada = !!call.envios_pausados_em;
    const aviso = pausada
      ? `Retomar envios pra ${call.lead.nome}?\n\nMacros pendentes vão voltar a disparar normalmente no próximo ciclo.`
      : `PAUSAR todos os envios pra ${call.lead.nome}?\n\n` +
        `Isso para AGORA: macros, lembretes, cadência de remarcação e respostas do agente. ` +
        `As mensagens que o lead mandar continuam sendo registradas. Você pode retomar a qualquer momento.`;
    if (!window.confirm(aviso)) return;
    setTogglePausa(true);
    setErroAcao(null);
    try {
      const c = pausada ? await api.retomarEnvios(id) : await api.pausarEnvios(id);
      setCall(c);
      carregarStatusEnvios();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setTogglePausa(false);
    }
  }

  async function handleToggleAgente() {
    if (!id || !call) return;
    const desligado = !!call.agente_desativado_em;
    const aviso = desligado
      ? `Religar o Claude pra responder ${call.lead.nome} automaticamente?`
      : `Desligar o Claude SÓ pra ${call.lead.nome}?\n\n` +
        `Macros e lembretes continuam normais. Quando ela responder, ` +
        `o sistema registra a mensagem e cria alerta pra você atender manualmente. ` +
        `Casos críticos (objeção, mídia, pediu humano) continuam alertando.`;
    if (!window.confirm(aviso)) return;
    setToggleAgente(true);
    setErroAcao(null);
    try {
      const c = desligado ? await api.religarAgente(id) : await api.desligarAgente(id);
      setCall(c);
      carregarStatusEnvios();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setToggleAgente(false);
    }
  }

  // Marcar o resultado muda mais que o card 01: o backend descarta as macros
  // pendentes, encerra lembretes e (no no-show) liga a remarcacao. Sem
  // recarregar na hora, o painel 02 e as listas seguiam mostrando o estado
  // antigo ate o proximo polling e parecia que o clique nao tinha salvo.
  function recarregarDepoisDoResultado() {
    void carregarStatusEnvios();
    void carregarAgendadas();
    void carregarTentativas();
  }

  async function handleMarcarRealizada(tipo: "primeira" | "remarcacao") {
    if (!id || !call) return;
    const comoVeio =
      tipo === "remarcacao"
        ? "compareceu numa REMARCAÇÃO (a call já tinha virado no-show)"
        : "compareceu DE PRIMEIRA (na call agendada)";
    const ok = window.confirm(
      `Confirmar que ${call.lead.nome} ${comoVeio}?\n\n` +
        `A call vai para REALIZADA.` +
        (call.estado === "no_show"
          ? "\nAs tentativas de remarcação pendentes serão encerradas."
          : ""),
    );
    if (!ok) return;
    setAcaoMarcacao(tipo);
    setErroAcao(null);
    try {
      const c = await api.marcarRealizada(id, tipo);
      setCall(c);
      recarregarDepoisDoResultado();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setAcaoMarcacao(null);
    }
  }

  async function handleMarcarNaoCompareceu() {
    if (!id || !call) return;
    const ok = window.confirm(
      `Confirmar que ${call.lead.nome} NÃO compareceu?\n\n` +
        `A call vai para NO-SHOW e a cadência de remarcação começa agora.`,
    );
    if (!ok) return;
    setAcaoMarcacao("nao_compareceu");
    setErroAcao(null);
    try {
      const c = await api.marcarNaoCompareceu(id);
      setCall(c);
      recarregarDepoisDoResultado();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setAcaoMarcacao(null);
    }
  }

  function toggleTexto(macroId: string) {
    setTextoExpandido((prev) => {
      const novo = new Set(prev);
      if (novo.has(macroId)) novo.delete(macroId);
      else novo.add(macroId);
      return novo;
    });
  }

  async function handleRegerar() {
    if (!id || !call) return;
    const ok = window.confirm(
      "Re-gerar macros pendentes?\n\nAs pendentes atuais são canceladas e novas são criadas pela seleção. Texto que você editou à mão é preservado. Macros já enviadas ficam intactas.",
    );
    if (!ok) return;
    setRegerando(true);
    setErroAcao(null);
    try {
      const rel = await api.gerarMacros(id, true);
      await carregarAgendadas();
      // O relatório da geração não pode morrer em silêncio (QA 05/11/2026):
      // macro pulada tem motivo e o gestor precisa ler.
      if (rel.erro) {
        registrarErroAcao(new Error(`A geração falhou: ${rel.erro}`));
      } else if (rel.puladas.length > 0) {
        window.alert(
          `${rel.geradas} macro(s) gerada(s). ${rel.puladas.length} ficaram de fora:\n\n` +
            rel.puladas.map((p) => `• ${p.titulo}: ${p.motivo}`).join("\n"),
        );
      }
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setRegerando(false);
    }
  }

  async function handleEnviarMacroAgora(macroId: string) {
    if (!id) return;
    const ok = window.confirm(
      "Enviar esta macro AGORA, no grupo, ignorando o horário programado?\n\n" +
        "Só funciona se o lead já entrou no grupo e a call não estiver pausada/encerrada.",
    );
    if (!ok) return;
    setEnviandoMacroId(macroId);
    setErroAcao(null);
    try {
      await api.enviarMacroAgora(id, macroId);
      await carregarAgendadas();
      await carregarMensagens();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setEnviandoMacroId(null);
    }
  }

  async function handleCancelarMacro(macroId: string, titulo: string) {
    if (!id) return;
    const ok = window.confirm(
      `Cancelar a macro "${titulo}"?\n\n` +
        "Ela NÃO será enviada e sai da fila desta call. O registro fica no " +
        "histórico como cancelada. Esta ação não reenvia nada.",
    );
    if (!ok) return;
    setCancelandoMacroId(macroId);
    setErroAcao(null);
    try {
      await api.cancelarMacroAgendada(id, macroId);
      await carregarAgendadas();
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setCancelandoMacroId(null);
    }
  }

  // Carrega ao montar
  useEffect(() => {
    carregar();
    carregarMensagens();
    carregarTentativas();
    carregarStatusEnvios();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Fila de macros: nasce DEPOIS do grupo (criado ou adotado) e o polling de
  // 5 s so liga com pendente. Recarrega em cada transicao de estado/grupo,
  // senao a 1a leitura (vazia) ficava na tela ate um F5.
  useEffect(() => {
    if (!call) return;
    carregarAgendadas();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, call?.estado, call?.grupo?.id]);

  // Lembretes no privado: realizada, no-show e edicao de data mexem neles no
  // backend, entao recarrega a cada mudanca de estado ou data da call.
  useEffect(() => {
    if (!call) return;
    carregarLembretes();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, call?.estado, call?.data_hora]);

  // Polling do status de envios a cada 15s, mais lento que macros/mensagens
  // porque o calculo no backend agrega varias tabelas. Suficiente pra UI.
  // Recarrega tambem a call (silencioso): o selo "lead no grupo" e o estado
  // mudam por acoes do backend (adocao em background, polling de entrada) e
  // antes so atualizavam com reload manual da pagina (fix 2026-06-10).
  // Com o polling de 2 s ativo, a call ja esta fresca: nao le duas vezes.
  useEffect(() => {
    if (!id) return;
    pollStatusRef.current = window.setInterval(() => {
      carregarStatusEnvios();
      carregarLembretes();
      if (pollTimerRef.current === null) carregar(true);
    }, 15000);
    return () => {
      if (pollStatusRef.current) {
        window.clearInterval(pollStatusRef.current);
        pollStatusRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Polling leve da timeline (10s): captura inbound do lead em quase real time
  useEffect(() => {
    if (!id) return;
    pollMensagensRef.current = window.setInterval(() => {
      carregarMensagens();
      carregarTentativas();
    }, 10000);
    return () => {
      if (pollMensagensRef.current) {
        window.clearInterval(pollMensagensRef.current);
        pollMensagensRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Polling do card "Macros programadas" enquanto houver pendentes
  useEffect(() => {
    if (!agendadas) return;
    const temPendentes = agendadas.some((m) => m.estado === "pendente");
    if (!temPendentes) {
      if (pollAgendadasRef.current) {
        window.clearInterval(pollAgendadasRef.current);
        pollAgendadasRef.current = null;
      }
      return;
    }
    if (pollAgendadasRef.current) return;
    pollAgendadasRef.current = window.setInterval(carregarAgendadas, 5000);
    return () => {
      if (pollAgendadasRef.current) {
        window.clearInterval(pollAgendadasRef.current);
        pollAgendadasRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agendadas]);

  // Polling enquanto o grupo esta nascendo em background (grupo_criando ou a
  // janela de 90 s logo apos o cadastro). Cada resposta re-renderiza e
  // reavalia a janela, entao o poll para sozinho ao sair dela.
  // SEMPRE silencioso: nao limpa erro de acao nem pisca loading.
  const pollRapido = call !== null && grupoEmProcessamento(call, Date.now());
  useEffect(() => {
    if (!pollRapido) return;
    pollTimerRef.current = window.setInterval(() => carregar(true), 2000);
    return () => {
      if (pollTimerRef.current) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pollRapido]);

  async function handleTentarDeNovo() {
    if (!id || !call) return;
    // Com erro registrado a call pode ja ter um grupo com o lead (adocao que
    // falhou no meio): criar pelo chip aqui nasce como 2o grupo.
    if (call.erro_criacao_grupo) {
      const ok = window.confirm(
        `Criar um grupo NOVO pelo chip pra ${call.lead.nome}?\n\n` +
          `Se já existe um grupo com esse lead no WhatsApp, isso cria um SEGUNDO grupo. ` +
          `Pra usar o que já existe, cancele e clique em "Conectar grupo existente".`,
      );
      if (!ok) return;
    }
    setRetrying(true);
    setErroAcao(null);
    try {
      const c = await api.acionarCriarGrupo(id);
      setCall(c);
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setRetrying(false);
    }
  }

  async function handleRefazerEntrada() {
    if (!id) return;
    setRetrying(true);
    setErroAcao(null);
    try {
      const c = await api.acionarRefazerEntrada(id);
      setCall(c);
    } catch (e) {
      registrarErroAcao(e);
    } finally {
      setRetrying(false);
    }
  }

  async function handleConectarGrupo() {
    if (!id) return;
    if (!grupoConectar || (grupoConectar.tipo === "link" && !grupoConectar.link.trim())) {
      setErroConectar("Escolha o grupo na lista ou cole o link de convite.");
      return;
    }
    setConectando(true);
    setErroConectar(null);
    try {
      const escolha =
        grupoConectar.tipo === "jid"
          ? { group_jid: grupoConectar.group_jid, nome: grupoConectar.nome }
          : { link: grupoConectar.link.trim() };
      const c = await api.acionarConectarGrupo(id, escolha);
      setCall(c);
      setModalConectar(false);
      setGrupoConectar(null);
    } catch (e) {
      // Erro fica DENTRO do modal, onde o usuario esta olhando
      setErroConectar(e instanceof Error ? e.message : String(e));
    } finally {
      setConectando(false);
    }
  }

  function fecharModalConectar() {
    if (conectando) return;
    setModalConectar(false);
    setErroConectar(null);
    setGrupoConectar(null);
  }

  async function handleExcluir() {
    if (!id || !call) return;
    const nomeLead = call.lead.nome;
    const totalMacros = call.macros_selecionadas.length;
    const aviso =
      `Excluir COMPLETAMENTE a call de ${nomeLead}?\n\n` +
      `Isso apaga do banco:\n` +
      `  • a call em si\n` +
      `  • ${totalMacros} macro${totalMacros === 1 ? "" : "s"} selecionada${totalMacros === 1 ? "" : "s"}\n` +
      `  • o grupo de WhatsApp registrado (não toca no grupo real)\n` +
      `  • todas as mensagens trocadas\n\n` +
      `O lead permanece. Esta ação não pode ser desfeita.`;
    if (!window.confirm(aviso)) return;
    setExcluindo(true);
    setErroAcao(null);
    try {
      await api.excluirCall(id);
      navigate("/calls");
    } catch (e) {
      registrarErroAcao(e);
      setExcluindo(false);
    }
  }

  // Erro de carregamento inicial: tela cheia, mas com saida (retry + voltar).
  if (erroCarregamento && !call) {
    return (
      <div className="mx-auto max-w-lg py-16">
        <div className="rounded-xl border border-danger/40 bg-danger/10 p-6" role="alert">
          <div className="flex items-center gap-2 text-sm font-medium text-[color:var(--danger-soft)]">
            <AlertTriangle size={16} strokeWidth={1.75} aria-hidden />
            Não deu pra carregar esta call
          </div>
          <p className="mt-2 break-words text-sm text-[color:var(--danger-soft)]">{erroCarregamento}</p>
          <p className="mt-2 text-xs" style={{ color: "var(--text-2)" }}>
            Pode ser o sistema fora do ar ou a call não existe mais.
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              onClick={handleRecarregarPagina}
              disabled={recarregando}
              className="btn-primary text-sm"
            >
              {recarregando ? (
                <>
                  <Loader2 size={16} className="animate-spin" aria-hidden /> Carregando...
                </>
              ) : (
                <>
                  <RefreshCw size={16} strokeWidth={1.75} aria-hidden /> Tentar de novo
                </>
              )}
            </button>
            <Link to="/calls" className="btn-ghost text-sm">
              Voltar pra lista de calls
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (!call) {
    return (
      <div
        className="flex items-center justify-center gap-2 py-16 text-sm"
        style={{ color: "var(--text-2)" }}
      >
        <Loader2 size={16} className="animate-spin" aria-hidden />
        Carregando call...
      </div>
    );
  }

  const funilLabel = rotuloFunil(call.funil);
  // Janela pos-cadastro: a adocao/criacao ainda esta gravando em background.
  const grupoProcessando = pollRapido && call.estado === "cadastrada";
  const podeRetentarGrupo =
    !call.grupo &&
    (call.estado === "cadastrada" || call.estado === "grupo_criando") &&
    !grupoProcessando;
  const podeRefazerEntrada = call.grupo && call.grupo.metodo_entrada !== "add_direto";
  const enviosPausados = !!call.envios_pausados_em;
  const agenteDesligado = !!call.agente_desativado_em;
  // Editar so faz sentido enquanto a call tem futuro. Espelha os portoes do
  // backend (routers/calls.py::_checar_elegibilidade): retroativa nao tem
  // cadencia, call encerrada/no_show ja teve desfecho, e grupo_criando esta
  // com o grupo nascendo agora no WhatsApp.
  const podeEditar =
    call.origem_registro !== "retroativo" &&
    !["call_realizada", "cancelada", "no_show", "grupo_criando"].includes(call.estado);

  return (
    <>
      {avisoSalvo && (
        <div
          role="status"
          className="mb-6 flex items-start gap-3 rounded-lg border border-success/40 bg-success/10 p-4 text-sm"
          style={{ color: "var(--text-1)" }}
        >
          <Check size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" style={{ color: "var(--ok-soft)" }} aria-hidden />
          <span className="min-w-0 flex-1">{avisoSalvo}</span>
          <button
            type="button"
            onClick={() => setAvisoSalvo(null)}
            className="btn-ghost px-2 py-0.5 text-xs"
          >
            fechar
          </button>
        </div>
      )}
      {/* Erro de ACAO: painel dismissivel. A pagina continua inteira e usavel. */}
      {erroAcao && (
        <div
          ref={erroAcaoRef}
          role="alert"
          className="mb-6 flex items-start gap-3 rounded-lg border border-danger/40 bg-danger/10 p-4"
        >
          <AlertTriangle
            size={16}
            strokeWidth={1.75}
            className="mt-0.5 shrink-0 text-[color:var(--danger-soft)]"
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium text-[color:var(--danger-soft)]">A última ação falhou</div>
            <p className="mt-1 break-words text-sm text-[color:var(--danger-soft)]">{erroAcao}</p>
            <p className="mt-1 text-xs" style={{ color: "var(--text-2)" }}>
              A página continua funcionando. Ajuste o que for preciso e tente de novo.
            </p>
          </div>
          <button
            onClick={() => setErroAcao(null)}
            aria-label="Fechar alerta de erro"
            className="shrink-0 rounded-md p-1 text-[color:var(--danger-soft)] transition duration-150 hover:bg-danger/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger/70"
          >
            <X size={16} strokeWidth={1.75} aria-hidden />
          </button>
        </div>
      )}

      <header className="mb-8">
        <div className="label">
          <Link to="/calls" className="ghost-link">
            Calls
          </Link>{" "}
          / Detalhes
        </div>
        <h1 className="page-title mt-2 break-words">{call.lead.nome}</h1>

        {/* Linha de fatos da call: quando, em que estado, e o grupo */}
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <span className="status-pill is-ink">
            <Clock3 size={14} strokeWidth={1.75} aria-hidden />
            <span className="num">{formatarDataHora(call.data_hora)}</span>
          </span>
          {podeEditar && (
            <Link
              to={`/calls/${call.id}/editar?foco=data`}
              className="btn-ghost gap-1 px-3 py-1 text-xs"
            >
              <Pencil size={14} strokeWidth={1.75} aria-hidden />
              mudar data e hora
            </Link>
          )}
          <span className={`status-pill ${CHIP_PARA_PILL[ESTADO_CALL_COR[call.estado]] ?? ""}`}>
            <i className="status-pill-dot" aria-hidden />
            {ESTADO_LABEL[call.estado]}
          </span>

          {/* Indicador de ENTRADA NO GRUPO: visibilidade do que o Nous entendeu */}
          {!call.grupo ? (
            <span className="status-pill status-pill-muted">
              <Users size={14} strokeWidth={1.75} aria-hidden />
              Grupo ainda não criado
            </span>
          ) : call.grupo.entrou_em ? (
            <span className="status-pill is-ok">
              <i className="status-pill-dot animate-pulse-ok" aria-hidden />
              Lead no grupo desde{" "}
              <span className="num">{fmtDataHoraCurta(call.grupo.entrou_em)}</span>
            </span>
          ) : (
            <span className="status-pill is-warn">
              <i className="status-pill-dot" aria-hidden />
              Aguardando o lead entrar no grupo
            </span>
          )}
          {call.grupo && (
            <span className="status-pill status-pill-muted">
              {call.grupo.origem === "adotado" ? "grupo seu (adotado)" : "grupo criado pelo Nous"}
            </span>
          )}
        </div>
      </header>

      {/* 01 · RESULTADO DA CALL: SEMPRE manual. So este registro muda o estado;
          o sistema nunca marca presenca sozinho. */}
      <section className="mb-8">
        <SecaoTitulo numero="01" titulo="Resultado da call" />
        <div className="card p-5">
          {ESTADOS_PRE_CALL_MARCAVEL.includes(call.estado) && (
            <>
              <p className="text-xs" style={{ color: "var(--text-3)" }}>
                O sistema nunca marca presença sozinho. Diga o que aconteceu:
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  onClick={() => handleMarcarRealizada("primeira")}
                  disabled={acaoMarcacao !== null}
                  className="btn border border-success/40 bg-success/10 text-[color:var(--ok-soft)] hover:bg-success/20"
                  title="Lead compareceu na call originalmente agendada."
                >
                  {acaoMarcacao === "primeira" ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Marcando...
                    </>
                  ) : (
                    <>
                      <CheckCircle2 size={16} strokeWidth={1.75} aria-hidden /> Compareceu de
                      primeira
                    </>
                  )}
                </button>
                <button
                  onClick={() => handleMarcarRealizada("remarcacao")}
                  disabled={acaoMarcacao !== null}
                  className="btn border border-info/40 bg-info/10 text-info hover:bg-info/20"
                  title="Lead compareceu, mas era uma remarcação."
                >
                  {acaoMarcacao === "remarcacao" ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Marcando...
                    </>
                  ) : (
                    <>
                      <RotateCcw size={16} strokeWidth={1.75} aria-hidden /> Compareceu
                      (remarcação)
                    </>
                  )}
                </button>
                <button
                  onClick={handleMarcarNaoCompareceu}
                  disabled={acaoMarcacao !== null}
                  className="btn-danger"
                  title="Lead não compareceu. Vira no-show e liga a cadência de remarcação."
                >
                  {acaoMarcacao === "nao_compareceu" ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Marcando...
                    </>
                  ) : (
                    <>
                      <XCircle size={16} strokeWidth={1.75} aria-hidden /> Não compareceu
                    </>
                  )}
                </button>
              </div>
            </>
          )}

          {call.estado === "no_show" && (
            <>
              {/* Sem tentativa criada = o cron marcou só a métrica e está
                  esperando o SEU veredito (regra de 06/08): a régua de
                  recuperação ainda NÃO ligou. O botão vermelho abaixo é o que
                  liga. Com tentativas, o bloco vira só correção de engano. */}
              <p className="text-xs" style={{ color: "var(--text-3)" }}>
                {(tentativas?.length ?? 0) === 0
                  ? "Esta call está como no-show AGUARDANDO O SEU VEREDITO: nenhuma mensagem de recuperação foi enviada ainda. Confirme abaixo o que aconteceu."
                  : "Esta call está como no-show. Se na verdade o lead compareceu, corrija aqui: as cobranças de remarcação pendentes são encerradas."}
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {(tentativas?.length ?? 0) === 0 &&
                  call.origem_registro !== "retroativo" && (
                    <button
                      onClick={handleMarcarNaoCompareceu}
                      disabled={acaoMarcacao !== null}
                      className="btn-danger"
                      title="Confirma o no-show e liga a cadência de recuperação (a 1ª mensagem sai em ~1 minuto)."
                    >
                      {acaoMarcacao === "nao_compareceu" ? (
                        <>
                          <Loader2 size={16} className="animate-spin" aria-hidden /> Ligando...
                        </>
                      ) : (
                        <>
                          <XCircle size={16} strokeWidth={1.75} aria-hidden /> Não compareceu,
                          ligar recuperação
                        </>
                      )}
                    </button>
                  )}
                <button
                  onClick={() => handleMarcarRealizada("primeira")}
                  disabled={acaoMarcacao !== null}
                  className="btn border border-success/40 bg-success/10 text-[color:var(--ok-soft)] hover:bg-success/20"
                  title="Na verdade o lead compareceu na call original: corrige o no-show."
                >
                  {acaoMarcacao === "primeira" ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Marcando...
                    </>
                  ) : (
                    <>
                      <CheckCircle2 size={16} strokeWidth={1.75} aria-hidden /> Compareceu de
                      primeira
                    </>
                  )}
                </button>
                <button
                  onClick={() => handleMarcarRealizada("remarcacao")}
                  disabled={acaoMarcacao !== null}
                  className="btn border border-info/40 bg-info/10 text-info hover:bg-info/20"
                  title="Lead voltou e compareceu numa remarcação."
                >
                  {acaoMarcacao === "remarcacao" ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Marcando...
                    </>
                  ) : (
                    <>
                      <RotateCcw size={16} strokeWidth={1.75} aria-hidden /> Compareceu
                      (remarcação)
                    </>
                  )}
                </button>
              </div>
            </>
          )}

          {call.estado === "call_realizada" && (
            <div className="inline-flex items-center gap-2 rounded-md border border-success/40 bg-success/10 px-3 py-1.5 text-sm text-[color:var(--ok-soft)]">
              <CheckCircle2 size={16} strokeWidth={1.75} aria-hidden />
              Realizada
              {call.tipo_comparecimento
                ? `: ${TIPO_COMPARECIMENTO_LABEL[call.tipo_comparecimento]}`
                : ""}
            </div>
          )}

          {call.estado === "grupo_criando" && (
            <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              <Loader2 size={16} className="animate-spin" aria-hidden />
              O grupo ainda está sendo criado. O registro de resultado libera em seguida.
            </div>
          )}

          {call.estado === "cancelada" && (
            <p className="text-sm" style={{ color: "var(--text-3)" }}>
              Call cancelada. Sem resultado a registrar.
            </p>
          )}
        </div>
      </section>

      {/* 02 · ENVIOS E AGENTE: visao do que o sistema esta fazendo + botoes de panico */}
      <section className="mb-8">
        <SecaoTitulo numero="02" titulo="Envios e agente" />
        <div className="card space-y-4 p-5">
          {statusEnvios ? (
            <ul className="space-y-2 text-sm">
              <li className="flex items-start gap-2">
                {statusEnvios.mensagens.pausada ? (
                  <Pause size={16} strokeWidth={1.75} className="mt-0.5 shrink-0 text-[color:var(--warn-soft)]" aria-hidden />
                ) : statusEnvios.mensagens.pendentes === 0 ? (
                  <Inbox
                    size={16}
                    strokeWidth={1.75}
                    className="mt-0.5 shrink-0"
                    style={{ color: "var(--text-3)" }}
                    aria-hidden
                  />
                ) : statusEnvios.mensagens.aguardando_entrada_grupo ? (
                  <Clock3 size={16} strokeWidth={1.75} className="mt-0.5 shrink-0 text-[color:var(--warn-soft)]" aria-hidden />
                ) : (
                  <Send
                    size={16}
                    strokeWidth={1.75}
                    className="mt-0.5 shrink-0"
                    style={{ color: "var(--text-2)" }}
                    aria-hidden
                  />
                )}
                <span
                  style={{
                    color: statusEnvios.mensagens.pausada
                      ? "var(--warn-soft)"
                      : statusEnvios.mensagens.pendentes === 0
                        ? "var(--text-3)"
                        : statusEnvios.mensagens.aguardando_entrada_grupo
                          ? "var(--warn-soft)"
                          : "var(--text-1)",
                  }}
                >
                  {statusEnvios.mensagens.resumo}
                </span>
              </li>
              <li className="flex items-start gap-2">
                <Bot
                  size={16}
                  strokeWidth={1.75}
                  className="mt-0.5 shrink-0"
                  style={{
                    color:
                      statusEnvios.agente.estado === "ativo"
                        ? "var(--ok-soft)"
                        : statusEnvios.agente.estado === "envios_pausados"
                          ? "var(--warn-soft)"
                          : statusEnvios.agente.estado === "desativado_por_call" ||
                              statusEnvios.agente.estado === "shadow_mode"
                            ? "var(--text-2)"
                            : "var(--text-3)",
                  }}
                  aria-hidden
                />
                <span
                  style={{
                    color:
                      statusEnvios.agente.estado === "ativo"
                        ? "var(--ok-soft)"
                        : statusEnvios.agente.estado === "envios_pausados"
                          ? "var(--warn-soft)"
                          : statusEnvios.agente.estado === "desativado_por_call" ||
                              statusEnvios.agente.estado === "shadow_mode"
                            ? "var(--text-2)"
                            : "var(--text-3)",
                  }}
                >
                  {statusEnvios.agente.resumo}
                </span>
              </li>
              <li className="flex items-start gap-2">
                <RotateCcw
                  size={16}
                  strokeWidth={1.75}
                  className="mt-0.5 shrink-0"
                  style={{
                    color:
                      statusEnvios.reagendamento.estado === "ativo"
                        ? "var(--ok-soft)"
                        : statusEnvios.reagendamento.estado === "em_andamento"
                          ? "var(--text-2)"
                          : "var(--text-3)",
                  }}
                  aria-hidden
                />
                <span
                  style={{
                    color:
                      statusEnvios.reagendamento.estado === "ativo"
                        ? "var(--ok-soft)"
                        : statusEnvios.reagendamento.estado === "em_andamento"
                          ? "var(--text-2)"
                          : "var(--text-3)",
                  }}
                >
                  {statusEnvios.reagendamento.resumo}
                </span>
              </li>
            </ul>
          ) : (
            <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              <Loader2 size={16} className="animate-spin" aria-hidden />
              Carregando status de envios...
            </div>
          )}

          <div className="h-px" style={{ background: "var(--border-1)" }} aria-hidden />

          <div className="grid gap-3 md:grid-cols-2">
            {/* Botao de panico 1: pausa TUDO desta call */}
            <div
              className="flex items-center justify-between gap-4 p-4"
              style={{
                background: "var(--bg-2)",
                border: "1px solid var(--border-1)",
                borderRadius: "var(--r-card-sm)",
              }}
            >
              <div className="min-w-0">
                <div className="text-sm font-medium" style={{ color: "var(--text-1)" }}>
                  Envios automáticos
                </div>
                {enviosPausados ? (
                  <>
                    <div className="mt-1 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-[color:var(--warn-soft)]">
                      <span className="status-dot animate-pulse-dot bg-warning" aria-hidden />
                      pausados desde {fmtDataHoraCurta(call.envios_pausados_em!)}
                    </div>
                    <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                      Macros, lembretes, remarcação e agente não disparam até você retomar.
                    </p>
                  </>
                ) : (
                  <div className="mt-1 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-[color:var(--ok-soft)]">
                    <span className="status-dot animate-pulse-dot bg-success" aria-hidden />
                    ativos
                  </div>
                )}
              </div>
              <button
                onClick={handleTogglePausa}
                disabled={togglePausa}
                className={
                  enviosPausados
                    ? "btn shrink-0 border border-success/40 bg-success/10 text-[color:var(--ok-soft)] hover:bg-success/20"
                    : "btn shrink-0 border border-danger/40 bg-danger/10 text-[color:var(--danger-soft)] hover:bg-danger/20"
                }
                title={
                  enviosPausados
                    ? "Retoma macros, lembretes, remarcação e agente"
                    : "Para TUDO que o sistema envia pra essa lead nesta call"
                }
              >
                {togglePausa ? (
                  <>
                    <Loader2 size={16} className="animate-spin" aria-hidden /> Aguarde...
                  </>
                ) : enviosPausados ? (
                  <>
                    <Play size={16} strokeWidth={1.75} aria-hidden /> Retomar envios
                  </>
                ) : (
                  <>
                    <Pause size={16} strokeWidth={1.75} aria-hidden /> Pausar envios
                  </>
                )}
              </button>
            </div>

            {/* Botao de panico 2: desliga so o agente Claude nesta call */}
            <div
              className="flex items-center justify-between gap-4 p-4"
              style={{
                background: "var(--bg-2)",
                border: "1px solid var(--border-1)",
                borderRadius: "var(--r-card-sm)",
              }}
            >
              <div className="min-w-0">
                <div className="text-sm font-medium" style={{ color: "var(--text-1)" }}>
                  Agente (Claude)
                </div>
                {agenteDesligado ? (
                  <>
                    <div className="mt-1 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-[color:var(--warn-soft)]">
                      <span className="status-dot animate-pulse-dot bg-warning" aria-hidden />
                      desligado desde {fmtDataHoraCurta(call.agente_desativado_em!)}
                    </div>
                    <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                      Quando o lead responder, você recebe alerta pra atender manualmente.
                    </p>
                  </>
                ) : (
                  <div className="mt-1 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-[color:var(--ok-soft)]">
                    <span className="status-dot animate-pulse-dot bg-success" aria-hidden />
                    ativo nesta call
                  </div>
                )}
              </div>
              <button
                onClick={handleToggleAgente}
                disabled={toggleAgente}
                className={
                  agenteDesligado
                    ? "btn shrink-0 border border-success/40 bg-success/10 text-[color:var(--ok-soft)] hover:bg-success/20"
                    : "btn shrink-0 border border-warning/40 bg-warning/10 text-[color:var(--warn-soft)] hover:bg-warning/20"
                }
                title={
                  agenteDesligado
                    ? "Volta a deixar o Claude responder a lead"
                    : "Desliga só o Claude. Macros e lembretes continuam normais."
                }
              >
                {toggleAgente ? (
                  <>
                    <Loader2 size={16} className="animate-spin" aria-hidden /> Aguarde...
                  </>
                ) : agenteDesligado ? (
                  <>
                    <Bot size={16} strokeWidth={1.75} aria-hidden /> Religar Claude
                  </>
                ) : (
                  <>
                    <Bot size={16} strokeWidth={1.75} aria-hidden /> Desligar Claude
                  </>
                )}
              </button>
            </div>
          </div>

          <p className="text-xs" style={{ color: "var(--text-3)" }}>
            Botões de emergência. Afetam só esta call, não as outras.
          </p>
        </div>
      </section>

      {/* 03 · LEAD E CALL */}
      <section className="mb-8">
        <SecaoTitulo
          numero="03"
          titulo="Lead e call"
          direita={
            podeEditar ? (
              <Link to={`/calls/${call.id}/editar`} className="btn-ghost px-3 py-1.5 text-sm">
                <Pencil size={14} strokeWidth={1.75} aria-hidden />
                editar call
              </Link>
            ) : null
          }
        />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="card p-5">
            <div className="flex items-center justify-between gap-3">
              <div className="label">Lead</div>
              <button
                type="button"
                className="btn-ghost px-2 py-1 text-xs"
                onClick={() => setEditandoLead(true)}
              >
                <Pencil size={14} strokeWidth={1.75} aria-hidden />
                editar lead
              </button>
            </div>
            <EditarLeadModal
              open={editandoLead}
              onClose={() => setEditandoLead(false)}
              lead={call.lead}
              onSalvo={(l) => setCall((c) => (c ? { ...c, lead: { ...c.lead, ...l } } : c))}
            />
            <div className="mt-2 text-base" style={{ color: "var(--text-1)" }}>
              {call.lead.nome}
            </div>
            <div className="mt-1 num font-mono text-sm" style={{ color: "var(--text-2)" }}>
              {call.lead.numero_whatsapp}
            </div>
            {call.lead.observacao && (
              <div
                className="mt-3 p-3 text-xs"
                style={{
                  background: "var(--glass-2)",
                  borderRadius: "var(--r-chip)",
                  color: "var(--text-2)",
                }}
              >
                {call.lead.observacao}
              </div>
            )}
          </div>

          <div className="card p-5">
            <div className="label">Closer</div>
            {call.closer ? (
              <>
                <div className="mt-2 text-base" style={{ color: "var(--text-1)" }}>
                  {call.closer.nome}
                </div>
                <div className="mt-1 num font-mono text-sm" style={{ color: "var(--text-2)" }}>
                  {call.closer.numero_whatsapp}
                </div>
              </>
            ) : (
              <div className="mt-2 text-sm" style={{ color: "var(--text-3)" }}>
                Sem closer cadastrado (call antiga, antes da feature).
              </div>
            )}
          </div>

          <div className="card p-5">
            <div className="label">Funil</div>
            <div className="mt-2 text-base" style={{ color: "var(--text-1)" }}>
              {funilLabel}
            </div>
            {call.funil_texto_livre && (
              <div className="mt-1 text-sm" style={{ color: "var(--text-2)" }}>
                {call.funil_texto_livre}
              </div>
            )}
          </div>

          <div className="card p-5">
            <div className="label">Link da call</div>
            {call.link_call ? (
              <a
                href={call.link_call}
                target="_blank"
                rel="noreferrer"
                className="mt-2 inline-block break-all font-mono text-xs transition duration-150 hover:underline"
                style={{ color: "var(--ink-3)" }}
              >
                {call.link_call}
              </a>
            ) : (
              <div className="mt-2 text-sm" style={{ color: "var(--text-3)" }}>
                Sem link cadastrado.
              </div>
            )}
          </div>

          <div className="card p-5 md:col-span-2">
            <div className="label">Contexto</div>
            <div className="mt-2 whitespace-pre-wrap text-sm" style={{ color: "var(--text-1)" }}>
              {call.contexto}
            </div>
          </div>
        </div>
      </section>

      {/* 04 · GRUPO WHATSAPP */}
      <section className="mb-8">
        <SecaoTitulo
          numero="04"
          titulo="Grupo WhatsApp"
          direita={
            <div className="flex flex-wrap items-center gap-2">
              {podeRetentarGrupo && (
                <button
                  onClick={handleTentarDeNovo}
                  disabled={retrying}
                  className="btn-ghost gap-1.5 px-2 py-1 text-xs"
                >
                  {retrying ? (
                    <Loader2 size={14} className="animate-spin" aria-hidden />
                  ) : (
                    <RefreshCw size={14} strokeWidth={1.75} aria-hidden />
                  )}
                  {retrying
                    ? "Tentando..."
                    : call.erro_criacao_grupo
                      ? "Criar grupo NOVO pelo chip"
                      : "Tentar de novo"}
                </button>
              )}
              {podeRetentarGrupo && (
                <button
                  onClick={() => setModalConectar(true)}
                  className={
                    call.erro_criacao_grupo
                      ? "btn-primary gap-1.5 px-3 py-1 text-xs"
                      : "btn-ghost gap-1.5 px-2 py-1 text-xs"
                  }
                  title="Usar um grupo que você já criou na mão, colando o link de convite"
                >
                  <Link2 size={14} strokeWidth={1.75} aria-hidden />
                  Conectar grupo existente
                </button>
              )}
              {podeRefazerEntrada && (
                <button
                  onClick={handleRefazerEntrada}
                  disabled={retrying}
                  className="btn-ghost gap-1.5 px-2 py-1 text-xs"
                  title="Tenta adicionar o lead direto de novo e, se não der, reenvia o link de convite no individual"
                >
                  {retrying ? (
                    <Loader2 size={14} className="animate-spin" aria-hidden />
                  ) : (
                    <UserPlus size={14} strokeWidth={1.75} aria-hidden />
                  )}
                  {retrying ? "Refazendo..." : "Refazer entrada"}
                </button>
              )}
            </div>
          }
        />
        <div className="card p-5">
          {call.estado === "grupo_criando" && (
            <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-2)" }}>
              <Loader2 size={16} className="animate-spin" aria-hidden />
              Criando grupo no WhatsApp... a página atualiza sozinha.
            </div>
          )}

          {call.grupo && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <div className="text-sm font-medium" style={{ color: "var(--text-1)" }}>
                  {call.grupo.nome_grupo}
                </div>
                {call.grupo.origem === "adotado" && (
                  <span
                    className="chip chip-violet"
                    title="Grupo criado na mão e conectado pelo link"
                  >
                    grupo adotado
                  </span>
                )}
              </div>
              <div className="num break-all font-mono text-xs" style={{ color: "var(--text-3)" }}>
                Código do grupo: {call.grupo.group_jid ?? "sem código"}
              </div>
              {/* Decidido por `origem` + `entrou_em`, nao por `metodo_entrada`:
                  o banco rotula grupo adotado como link_individual mesmo sem o
                  Nous ter mandado link nenhum. */}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span style={{ color: "var(--text-3)" }}>Entrada do lead:</span>
                {call.grupo.metodo_entrada === "add_direto" ? (
                  <span className="chip chip-ok">
                    <CheckCircle2 size={12} strokeWidth={1.75} aria-hidden />
                    adicionado direto
                  </span>
                ) : call.grupo.entrou_em ? (
                  <span className="chip chip-ok">
                    <CheckCircle2 size={12} strokeWidth={1.75} aria-hidden />
                    entrou no grupo
                  </span>
                ) : call.grupo.origem === "adotado" ? (
                  <span className="chip chip-warn">
                    <AlertTriangle size={12} strokeWidth={1.75} aria-hidden />
                    lead ainda não está no grupo
                  </span>
                ) : call.grupo.metodo_entrada === "nao_entrou" ? (
                  <span className="chip chip-danger">
                    <XCircle size={12} strokeWidth={1.75} aria-hidden />
                    não entrou
                  </span>
                ) : call.grupo.tentativas_convite > 0 ? (
                  <span className="chip chip-warn">
                    <Send size={12} strokeWidth={1.75} aria-hidden />
                    link enviado ({call.grupo.tentativas_convite}x), aguardando entrar
                  </span>
                ) : call.estado === "grupo_criando" ? (
                  <span className="chip chip-mut">
                    <Loader2 size={12} className="animate-spin" aria-hidden />
                    processando...
                  </span>
                ) : (
                  <span className="chip chip-mut">sem registro de entrada</span>
                )}
              </div>
              {call.grupo.origem === "adotado" && !call.grupo.entrou_em && (
                <p className="text-xs" style={{ color: "var(--text-3)" }}>
                  O Nous confere a entrada a cada 30 s. Sem entrada até{" "}
                  <span className="num font-mono">
                    {fmtDataHoraAno(prazoEntradaGrupo(call.grupo.created_at))}
                  </span>{" "}
                  você recebe um alerta.
                </p>
              )}
              {call.grupo.link_convite_grupo && (
                <div className="text-xs" style={{ color: "var(--text-3)" }}>
                  Link de convite:{" "}
                  <a
                    href={call.grupo.link_convite_grupo}
                    target="_blank"
                    rel="noreferrer"
                    className="break-all font-mono transition duration-150 hover:underline"
                    style={{ color: "var(--ink-3)" }}
                  >
                    {call.grupo.link_convite_grupo}
                  </a>
                </div>
              )}
              {call.grupo.criado_em_wpp && (
                <div className="text-xs" style={{ color: "var(--text-3)" }}>
                  Criado em{" "}
                  <span className="num font-mono">
                    {fmtDataHoraAno(call.grupo.criado_em_wpp)}
                  </span>
                </div>
              )}
              {call.erro_criacao_grupo && call.grupo.metodo_entrada !== "add_direto" && (
                <div className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-xs text-[color:var(--warn-soft)]">
                  <AlertTriangle
                    size={14}
                    strokeWidth={1.75}
                    className="mt-px shrink-0"
                    aria-hidden
                  />
                  <span className="break-words">{call.erro_criacao_grupo}</span>
                </div>
              )}
            </div>
          )}

          {!call.grupo && call.estado !== "grupo_criando" && (
            <div className="text-sm" style={{ color: "var(--text-3)" }}>
              {call.erro_criacao_grupo ? (
                <div className="flex items-start gap-2 rounded-md border border-danger/40 bg-danger/10 p-3 text-xs text-[color:var(--danger-soft)]">
                  <AlertTriangle
                    size={14}
                    strokeWidth={1.75}
                    className="mt-px shrink-0"
                    aria-hidden
                  />
                  <span className="break-words">
                    O grupo não foi criado: {call.erro_criacao_grupo}
                  </span>
                </div>
              ) : grupoProcessando ? (
                <div className="flex items-center gap-2" style={{ color: "var(--text-2)" }}>
                  <Loader2 size={16} className="animate-spin" aria-hidden />
                  Preparando o grupo no WhatsApp... a página atualiza sozinha.
                </div>
              ) : (
                'Aguardando criação do grupo. Se demorar, use "Tentar de novo" acima.'
              )}
            </div>
          )}

          <Modal
            open={modalConectar}
            onClose={fecharModalConectar}
            title="Conectar grupo existente"
            size="md"
            travarOverlay={pickerCarregando}
          >
            <p className="text-sm" style={{ color: "var(--text-2)" }}>
              O Nous passa a gerenciar as macros desta call no grupo que você já
              criou, segurando os disparos até o lead entrar.
            </p>
            <div className="mt-4">
              <GrupoPicker
                value={grupoConectar}
                onChange={setGrupoConectar}
                onCarregandoChange={setPickerCarregando}
              />
            </div>
            {erroConectar && (
              <div
                role="alert"
                className="mt-3 flex items-start gap-2 rounded-md border border-danger/40 bg-danger/10 p-3 text-xs text-[color:var(--danger-soft)]"
              >
                <AlertTriangle
                  size={14}
                  strokeWidth={1.75}
                  className="mt-px shrink-0"
                  aria-hidden
                />
                <span className="break-words">{erroConectar}</span>
              </div>
            )}
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={fecharModalConectar} disabled={conectando} className="btn-ghost text-sm">
                Cancelar
              </button>
              <button
                onClick={handleConectarGrupo}
                disabled={
                  conectando ||
                  !grupoConectar ||
                  (grupoConectar.tipo === "link" && !grupoConectar.link.trim())
                }
                className="btn-primary text-sm"
              >
                {conectando ? (
                  <>
                    <Loader2 size={16} className="animate-spin" aria-hidden /> Conectando...
                  </>
                ) : (
                  "Conectar grupo"
                )}
              </button>
            </div>
          </Modal>
        </div>
      </section>

      {/* 05 · MACROS PROGRAMADAS (fila de disparo) */}
      <section className="mb-8">
        <SecaoTitulo
          numero="05"
          titulo="Macros programadas"
          direita={
            <div className="flex items-center gap-3">
              <span className="label num">
                {agendadas ? `${agendadas.length} na fila` : "..."}
              </span>
              <button
                onClick={handleRegerar}
                disabled={regerando}
                className="btn-ghost gap-1.5 px-2 py-1 text-xs"
                title="Apaga pendentes e gera de novo (mantém enviadas e falhas)"
              >
                {regerando ? (
                  <Loader2 size={14} className="animate-spin" aria-hidden />
                ) : (
                  <RefreshCw size={14} strokeWidth={1.75} aria-hidden />
                )}
                {regerando ? "Regerando..." : "Regerar pendentes"}
              </button>
            </div>
          }
        />
        <div className="card p-5">
          <p className="text-xs" style={{ color: "var(--text-3)" }}>
            Cada macro sai sozinha no horário programado. Pra forçar uma agora, use o botão
            "Enviar agora" na própria macro.
          </p>

          {agendadas === null && (
            <div
              className="mt-3 flex items-center gap-2 text-sm"
              style={{ color: "var(--text-3)" }}
            >
              {erroFila ? (
                <>
                  Não deu pra carregar as mensagens programadas.
                  <button type="button" className="underline" onClick={() => void carregarAgendadas()}>
                    Tentar de novo
                  </button>
                </>
              ) : (
                <>
                  <Loader2 size={16} className="animate-spin" aria-hidden />
                  Carregando fila...
                </>
              )}
            </div>
          )}

          {agendadas && agendadas.length === 0 && (
            <div className="mt-3 text-sm" style={{ color: "var(--text-3)" }}>
              <p>
                Nenhuma macro programada ainda. Quando o grupo for criado, o sistema gera
                automaticamente.
              </p>
              <button
                onClick={handleRegerar}
                disabled={regerando}
                className="btn-ghost mt-3 gap-1.5 px-3 py-1.5 text-xs"
              >
                {regerando ? (
                  <Loader2 size={14} className="animate-spin" aria-hidden />
                ) : (
                  <RefreshCw size={14} strokeWidth={1.75} aria-hidden />
                )}
                {regerando ? "Gerando..." : "Gerar macros agora"}
              </button>
            </div>
          )}

          {agendadas && agendadas.length > 0 && (
            <ol className="mt-4">
              {agendadas.map((m, i) => {
                const expandido = textoExpandido.has(m.id);
                const podeEditar = m.estado === "pendente";
                return (
                  <li key={m.id} className="relative pb-5 pl-6 last:pb-0">
                    {i < agendadas.length - 1 && (
                      <span
                        className="absolute left-[4px] top-4 h-full w-0"
                        style={{ borderLeft: "1.5px dotted var(--grid-dash)" }}
                        aria-hidden
                      />
                    )}
                    <span
                      className="absolute left-0 top-1 h-[10px] w-[10px] rounded-full"
                      style={{ background: ESTADO_AGENDADA_DOT[m.estado], boxShadow: "0 0 0 3px var(--card)" }}
                      aria-hidden
                    />

                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className={`chip ${ESTADO_AGENDADA_COR[m.estado]}`}>
                        <i className="chip-dot" aria-hidden />
                        {ESTADO_AGENDADA_LABEL[m.estado]}
                      </span>
                      <span className="text-sm" style={{ color: "var(--text-1)" }}>{m.titulo}</span>
                      <span className="funil-tag">
                        {FASE_LABEL[m.fase] ?? m.fase}
                      </span>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <>
                          {m.estado !== "enviada_manual" && (
                            <span className="num font-mono text-xs" style={{ color: "var(--text-2)" }}>
                              {fmtDataHoraAno(m.previsto_para)}
                            </span>
                          )}
                          {podeEditar && (
                            <button
                              onClick={() => setMacroEdicao(m)}
                              className="btn-ghost gap-1 px-2 py-1 text-xs"
                            >
                              <Pencil size={14} strokeWidth={1.75} aria-hidden />
                              Ajustar só esta mensagem
                            </button>
                          )}
                          {(m.estado === "pendente" || m.estado === "falhou") && (
                            <button
                              onClick={() => handleEnviarMacroAgora(m.id)}
                              disabled={enviandoMacroId !== null}
                              className="btn gap-1 border border-info/40 bg-info/10 px-2 py-1 text-xs text-info hover:bg-info/20"
                              title="Envia esta macro no grupo agora, ignorando o horário programado."
                            >
                              {enviandoMacroId === m.id ? (
                                <>
                                  <Loader2 size={14} className="animate-spin" aria-hidden />
                                  Enviando...
                                </>
                              ) : (
                                <>
                                  <Zap size={14} strokeWidth={1.75} aria-hidden />
                                  Enviar agora
                                </>
                              )}
                            </button>
                          )}
                          {m.estado === "pendente" && (
                            <button
                              onClick={() => handleCancelarMacro(m.id, m.titulo)}
                              disabled={cancelandoMacroId !== null}
                              className="btn gap-1 border border-danger/40 bg-danger/10 px-2 py-1 text-xs text-[color:var(--danger-soft)] hover:bg-danger/20"
                              title="Cancela esta macro: ela não será enviada."
                            >
                              {cancelandoMacroId === m.id ? (
                                <>
                                  <Loader2 size={14} className="animate-spin" aria-hidden />
                                  Cancelando...
                                </>
                              ) : (
                                <>
                                  <Ban size={14} strokeWidth={1.75} aria-hidden />
                                  Cancelar
                                </>
                              )}
                            </button>
                          )}
                          {m.enviado_em && (
                            <span className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
                              enviada {fmtDataHoraAno(m.enviado_em)}
                            </span>
                          )}
                          {m.estado === "enviada_manual" && (
                            <span className="font-mono text-xs" style={{ color: "var(--text-3)" }}>
                              enviada por você, fora do Nous
                            </span>
                          )}
                      </>
                    </div>

                    {m.erro_ultimo_envio && (
                      <div className="mt-2 flex items-start gap-1.5 rounded-md border border-danger/40 bg-danger/10 px-2 py-1.5 text-xs text-[color:var(--danger-soft)]">
                        <AlertTriangle
                          size={14}
                          strokeWidth={1.75}
                          className="mt-px shrink-0"
                          aria-hidden
                        />
                        <span className="break-words">
                          {m.erro_ultimo_envio}
                          {m.tentativas_envio > 0 &&
                            ` (${m.tentativas_envio} tentativa${m.tentativas_envio === 1 ? "" : "s"})`}
                        </span>
                      </div>
                    )}

                    <button
                      onClick={() => toggleTexto(m.id)}
                      className="ghost-link mt-2 inline-flex items-center gap-1 text-xs"
                    >
                      {expandido ? (
                        <ChevronDown size={14} strokeWidth={1.75} aria-hidden />
                      ) : (
                        <ChevronRight size={14} strokeWidth={1.75} aria-hidden />
                      )}
                      {expandido ? "Esconder texto" : "Ver texto que será enviado"}
                    </button>
                    {expandido && (
                      <div
                        className="mt-2 whitespace-pre-wrap p-3 font-mono text-xs"
                        style={{
                          background: "var(--bg-1)",
                          border: "1px solid var(--border-1)",
                          borderRadius: "var(--r-ctl)",
                          color: "var(--text-2)",
                        }}
                      >
                        {m.texto_renderizado}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          )}
          {id && (
            <EditarMacroModal
              open={macroEdicao !== null}
              onClose={() => setMacroEdicao(null)}
              callId={id}
              macro={macroEdicao}
              onSalvo={carregarAgendadas}
            />
          )}
        </div>
      </section>

      {/* 06 · LEMBRETES NO PRIVADO */}
      <section className="mb-8">
        <SecaoTitulo
          numero="06"
          titulo="Lembretes no privado"
          direita={
            estadoLembretes ? (
              <span
                className={`chip ${
                  estadoLembretes.freio.ligado
                    ? "chip-danger"
                    : !estadoLembretes.ativo
                      ? "chip-mut"
                      : estadoLembretes.modo_teste
                        ? "chip-warn"
                        : "chip-ok"
                }`}
              >
                <i className="chip-dot" aria-hidden />
                {estadoLembretes.freio.ligado
                  ? "freio ligado"
                  : !estadoLembretes.ativo
                    ? "envio desligado"
                    : estadoLembretes.modo_teste
                      ? "modo teste"
                      : "envio ligado"}
              </span>
            ) : undefined
          }
        />
        <div className="card p-5">
          {estadoLembretes?.freio.ligado && (
            <div
              role="alert"
              className="mb-4 flex flex-wrap items-start gap-3 rounded-lg border border-danger/40 bg-danger/10 p-4"
            >
              <ShieldAlert
                size={16}
                strokeWidth={1.75}
                className="mt-0.5 shrink-0 text-[color:var(--danger-soft)]"
                aria-hidden
              />
              <div className="min-w-0 flex-1 text-sm text-[color:var(--danger-soft)]">
                <div className="font-medium">O freio dos privados está ligado</div>
                <p className="mt-1">
                  Nenhum lembrete no privado sai, de nenhuma call
                  {estadoLembretes.freio.desde
                    ? `, desde ${formatarDiaHora(estadoLembretes.freio.desde)}`
                    : ""}
                  . Ele liga sozinho quando o WhatsApp dá sinal de restrição no chip e só
                  solta à mão.
                </p>
                {estadoLembretes.freio.motivo && (
                  <p className="mt-1 break-words text-xs">Motivo registrado {estadoLembretes.freio.motivo}</p>
                )}
              </div>
              <button
                onClick={() => {
                  setErroFreio(null);
                  setModalFreio(true);
                }}
                className="btn-danger shrink-0"
              >
                Soltar freio
              </button>
            </div>
          )}

          <p className="text-xs" style={{ color: "var(--text-3)" }}>
            Mensagem no privado do lead (nunca no grupo) avisando que o nosso especialista já está com tudo
            pronto. Só sai depois que o lead entrou no grupo, um por vez
            {estadoLembretes
              ? `, até ${estadoLembretes.teto_dia} por dia (${estadoLembretes.enviados_hoje} hoje)`
              : ""}
            .
          </p>
          {estadoLembretes && !estadoLembretes.ativo && (
            <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
              O envio está desligado. Os lembretes ficam prontos e saem quando ligar.
            </p>
          )}
          {estadoLembretes && estadoLembretes.ativo && estadoLembretes.modo_teste && (
            <p className="mt-1 text-xs" style={{ color: "var(--warn-soft)" }}>
              Modo teste ligado. O lembrete é só simulado, nada sai pro lead.
            </p>
          )}

          {lembretes === null && !erroLembretes && (
            <div className="mt-3 flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              <Loader2 size={16} className="animate-spin" aria-hidden />
              Carregando lembretes...
            </div>
          )}

          {lembretes === null && erroLembretes && (
            <div className="mt-3 flex items-start gap-1.5 text-sm" style={{ color: "var(--danger-soft)" }}>
              <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
              <span className="break-words">Não deu pra carregar os lembretes ({erroLembretes})</span>
            </div>
          )}

          {lembretes && lembretes.length === 0 && (
            <div className="mt-3 text-sm" style={{ color: "var(--text-3)" }}>
              Esta call não tem lembretes no privado. Calls marcadas antes dessa função existir
              ganham os lembretes quando a lista das calls já agendadas for aplicada.
            </div>
          )}

          {lembretes && lembretes.length > 0 && (
            <ol className="mt-4">
              {lembretes.map((l, i) => {
                const expandido = lembreteExpandido.has(l.id);
                const podeCancelar = ESTADOS_LEMBRETE_ABERTOS.has(l.estado);
                return (
                  <li key={l.id} className="relative pb-5 pl-6 last:pb-0">
                    {i < lembretes.length - 1 && (
                      <span
                        className="absolute left-[4px] top-4 h-full w-0"
                        style={{ borderLeft: "1.5px dotted var(--grid-dash)" }}
                        aria-hidden
                      />
                    )}
                    <span
                      className="absolute left-0 top-1 h-[10px] w-[10px] rounded-full"
                      style={{ background: LEMBRETE_DOT[l.estado], boxShadow: "0 0 0 3px var(--card)" }}
                      aria-hidden
                    />

                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className={`chip ${LEMBRETE_COR[l.estado]}`}>
                        <i className="chip-dot" aria-hidden />
                        {ESTADO_LEMBRETE_LABEL[l.estado]}
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-sm" style={{ color: "var(--text-1)" }}>
                        <MessageCircle size={14} strokeWidth={1.75} style={{ color: "var(--text-3)" }} aria-hidden />
                        {TIPO_LEMBRETE_LABEL[l.tipo]}
                      </span>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      {l.previsto_para && (
                        <span className="num font-mono text-xs" style={{ color: "var(--text-2)" }}>
                          {podeCancelar ? "sai" : "previsto"} {formatarDiaHora(l.previsto_para)}
                        </span>
                      )}
                      {l.enviado_em && (
                        <span className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
                          {l.estado === "simulado" ? "simulado" : "enviado"} {formatarDiaHora(l.enviado_em)}
                        </span>
                      )}
                      {podeCancelar && (
                        <button
                          onClick={() => handleCancelarLembrete(l)}
                          disabled={cancelandoLembrete !== null}
                          className="btn gap-1 border border-danger/40 bg-danger/10 px-2 py-1 text-xs text-[color:var(--danger-soft)] hover:bg-danger/20"
                          title="Cancela este lembrete, ele não vai sair pro lead"
                        >
                          {cancelandoLembrete === l.id ? (
                            <>
                              <Loader2 size={14} className="animate-spin" aria-hidden />
                              Cancelando...
                            </>
                          ) : (
                            <>
                              <Ban size={14} strokeWidth={1.75} aria-hidden />
                              Cancelar
                            </>
                          )}
                        </button>
                      )}
                    </div>

                    {l.motivo && (
                      <div
                        className={
                          l.estado === "falhou"
                            ? "mt-2 flex items-start gap-1.5 rounded-md border border-danger/40 bg-danger/10 px-2 py-1.5 text-xs text-[color:var(--danger-soft)]"
                            : "mt-1.5 text-xs"
                        }
                        style={l.estado === "falhou" ? undefined : { color: "var(--text-3)" }}
                      >
                        {l.estado === "falhou" && (
                          <AlertTriangle size={14} strokeWidth={1.75} className="mt-px shrink-0" aria-hidden />
                        )}
                        <span className="break-words">
                          {l.motivo}
                          {l.tentativas > 0 &&
                            ` (${l.tentativas} tentativa${l.tentativas === 1 ? "" : "s"})`}
                        </span>
                      </div>
                    )}

                    <button
                      onClick={() => toggleTextoLembrete(l.id)}
                      className="ghost-link mt-2 inline-flex items-center gap-1 text-xs"
                    >
                      {expandido ? (
                        <ChevronDown size={14} strokeWidth={1.75} aria-hidden />
                      ) : (
                        <ChevronRight size={14} strokeWidth={1.75} aria-hidden />
                      )}
                      {expandido
                        ? "Esconder texto"
                        : l.estado === "enviado" || l.estado === "simulado"
                          ? "Ver texto que saiu"
                          : "Ver texto que será enviado"}
                    </button>
                    {podeCancelar && rascunhoLembrete[l.id] === undefined && (
                      <button
                        onClick={() => setRascunhoLembrete((r) => ({ ...r, [l.id]: l.modelo ?? "" }))}
                        className="ghost-link ml-3 mt-2 inline-flex items-center gap-1 text-xs"
                      >
                        <Pencil size={13} strokeWidth={1.75} aria-hidden />
                        Editar texto{l.texto_proprio ? " (editado nesta call)" : ""}
                      </button>
                    )}
                    {rascunhoLembrete[l.id] !== undefined && (
                      <div className="mt-2 space-y-2">
                        <textarea
                          className="input min-h-[130px] whitespace-pre-wrap"
                          aria-label={`Texto do lembrete ${TIPO_LEMBRETE_LABEL[l.tipo]}`}
                          value={rascunhoLembrete[l.id]}
                          onChange={(e) => setRascunhoLembrete((r) => ({ ...r, [l.id]: e.target.value }))}
                        />
                        <div className="text-xs" style={{ color: "var(--text-3)" }}>
                          Vale só pra esta call. Os campos {"{nome}"} e {"{hora}"} são preenchidos sozinhos.
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            onClick={() => handleSalvarTextoLembrete(l)}
                            disabled={salvandoTextoLembrete !== null}
                            className="btn-primary px-3 py-1.5 text-xs"
                          >
                            {salvandoTextoLembrete === l.id ? "Salvando..." : "Salvar texto"}
                          </button>
                          <button
                            onClick={() => setRascunhoLembrete((r) => ({ ...r, [l.id]: l.modelo_padrao ?? "" }))}
                            className="btn-ghost px-2 py-1 text-xs"
                          >
                            voltar pro texto padrão
                          </button>
                          <button onClick={() => fecharEditorLembrete(l.id)} className="btn-ghost px-2 py-1 text-xs">
                            fechar sem salvar
                          </button>
                        </div>
                      </div>
                    )}
                    {expandido && (
                      <div
                        className="mt-2 whitespace-pre-wrap p-3 font-mono text-xs"
                        style={{
                          background: "var(--bg-1)",
                          border: "1px solid var(--border-1)",
                          borderRadius: "var(--r-ctl)",
                          color: "var(--text-2)",
                        }}
                      >
                        {l.texto}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          )}

          <Modal open={modalFreio} onClose={fecharModalFreio} title="Soltar o freio dos privados?" size="md">
            <div className="space-y-4 text-sm" style={{ color: "var(--text-2)" }}>
              <p>
                O freio liga sozinho quando o WhatsApp dá sinal de restrição no chip. Soltar faz
                os lembretes no privado de TODAS as calls voltarem a sair no próximo ciclo.
              </p>
              <p>Só solte se você já conferiu o chip e ele está saudável.</p>
              {erroFreio && (
                <div className="flex items-start gap-1.5 rounded-md border border-danger/40 bg-danger/10 px-2 py-1.5 text-xs text-[color:var(--danger-soft)]">
                  <AlertTriangle size={14} strokeWidth={1.75} className="mt-px shrink-0" aria-hidden />
                  <span className="break-words">{erroFreio}</span>
                </div>
              )}
              <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
                <button
                  type="button"
                  onClick={fecharModalFreio}
                  disabled={soltandoFreio}
                  className="btn-ghost justify-center"
                >
                  Deixar ligado
                </button>
                <button
                  type="button"
                  onClick={handleSoltarFreio}
                  disabled={soltandoFreio}
                  className="btn-danger justify-center"
                >
                  {soltandoFreio ? (
                    <>
                      <Loader2 size={16} className="animate-spin" aria-hidden /> Soltando...
                    </>
                  ) : (
                    "Soltar o freio"
                  )}
                </button>
              </div>
            </div>
          </Modal>
        </div>
      </section>
      {/* 07 · CONVERSA COM O LEAD */}
      <section className="mb-8">
        <SecaoTitulo
          numero="07"
          titulo="Conversa com o lead"
          direita={
            <span className="label num">
              {mensagens
                ? `${mensagens.length} mensagem${mensagens.length === 1 ? "" : "s"}`
                : "..."}
            </span>
          }
        />
        <div className="card p-5">
          {mensagens === null && (
            <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              {erroConversa ? (
                <>
                  Não deu pra carregar a conversa.
                  <button type="button" className="underline" onClick={() => void carregarMensagens()}>
                    Tentar de novo
                  </button>
                </>
              ) : (
                <>
                  <Loader2 size={16} className="animate-spin" aria-hidden />
                  Carregando conversa...
                </>
              )}
            </div>
          )}
          {mensagens && mensagens.length === 0 && (
            <div className="text-sm" style={{ color: "var(--text-3)" }}>
              Sem mensagens nesta call ainda. Mensagens do lead e mensagens enviadas pelo Nous
              aparecem aqui sozinhas.
            </div>
          )}
          {mensagens && mensagens.length > 0 && (
            <ol className="space-y-2">
              {mensagens.map((m) => {
                const isLead = m.origem === "lead";
                return (
                  <li key={m.id} className={`flex ${isLead ? "justify-start" : "justify-end"}`}>
                    <div className="max-w-[80%] px-3 py-2" style={ORIGEM_BOLHA[m.origem]}>
                      <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] uppercase tracking-wide opacity-75">
                        <span>{ORIGEM_LABEL[m.origem]}</span>
                        <span aria-hidden>·</span>
                        <span>{m.canal === "grupo" ? "grupo" : "individual"}</span>
                        {m.tipo_midia !== "texto" && (
                          <>
                            <span aria-hidden>·</span>
                            <span>{m.tipo_midia}</span>
                          </>
                        )}
                        {m.enviado_em_wpp && (
                          <>
                            <span aria-hidden>·</span>
                            <span>{fmtDataHoraCurta(m.enviado_em_wpp)}</span>
                          </>
                        )}
                      </div>
                      <div className="whitespace-pre-wrap text-sm">
                        {m.texto || <span className="opacity-60">(sem texto)</span>}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      </section>

      {/* 08 · CADENCIA DE REMARCACAO */}
      <section className="mb-8">
        <SecaoTitulo
          numero="08"
          titulo="Cadência de remarcação"
          direita={
            tentativas && tentativas.length > 0 ? (
              <span className="label num">
                {tentativas.length} tentativa{tentativas.length === 1 ? "" : "s"}
              </span>
            ) : undefined
          }
        />
        <div className="card p-5">
          {tentativas === null && (
            <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              <Loader2 size={16} className="animate-spin" aria-hidden />
              Carregando cadência...
            </div>
          )}
          {tentativas && tentativas.length === 0 && (
            <div className="text-sm" style={{ color: "var(--text-3)" }}>
              Nenhuma tentativa de remarcação. A cadência liga sozinha depois que um no-show é
              confirmado.
            </div>
          )}
          {tentativas && tentativas.length > 0 && (
            <>
              <p className="text-xs" style={{ color: "var(--text-3)" }}>
                Disparada após no-show. Lead respondeu? Pausamos. Após 48h de silêncio,
                retomamos a próxima. Sem resposta após a 6ª, vira lead perdido.
              </p>
              <ol className="mt-4">
                {tentativas.map((t, i) => (
                  <li key={t.id} className="relative pb-4 pl-6 last:pb-0">
                    {i < tentativas.length - 1 && (
                      <span
                        className="absolute left-[4px] top-4 h-full w-0"
                        style={{ borderLeft: "1.5px dotted var(--grid-dash)" }}
                        aria-hidden
                      />
                    )}
                    <span
                      className="absolute left-0 top-1 h-[10px] w-[10px] rounded-full"
                      style={{ background: TENTATIVA_DOT[t.estado], boxShadow: "0 0 0 3px var(--card)" }}
                      aria-hidden
                    />
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
                        D{t.numero_tentativa}
                      </span>
                      <span className={`chip ${TENTATIVA_COR[t.estado]}`}>
                        <i className="chip-dot" aria-hidden />
                        {TENTATIVA_LABEL[t.estado]}
                      </span>
                      {t.enviado_em ? (
                        <span className="num font-mono text-xs" style={{ color: "var(--text-2)" }}>
                          enviada {fmtDataHoraCurta(t.enviado_em)}
                        </span>
                      ) : t.previsto_para ? (
                        <span className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
                          prevista {fmtDataHoraCurta(t.previsto_para)}
                        </span>
                      ) : null}
                    </div>
                    {t.erro_ultimo_envio && (
                      <div className="mt-1.5 flex items-start gap-1.5 rounded-md border border-danger/40 bg-danger/10 px-2 py-1.5 text-xs text-[color:var(--danger-soft)]">
                        <AlertTriangle
                          size={14}
                          strokeWidth={1.75}
                          className="mt-px shrink-0"
                          aria-hidden
                        />
                        <span className="break-words">{t.erro_ultimo_envio}</span>
                      </div>
                    )}
                  </li>
                ))}
              </ol>
            </>
          )}
        </div>
      </section>

      {/* 09 · MACROS SELECIONADAS (snapshot do cadastro) */}
      <section className="mb-8">
        <SecaoTitulo
          numero="09"
          titulo="Macros selecionadas"
          direita={
            <span className="label num">
              {call.macros_selecionadas.length} selecionada
              {call.macros_selecionadas.length === 1 ? "" : "s"}
            </span>
          }
        />
        <div className="card p-5">
          {call.macros_selecionadas.length === 0 ? (
            <div className="text-sm" style={{ color: "var(--text-3)" }}>
              Nenhuma macro foi selecionada pra esta call.
            </div>
          ) : (
            <ul
              className="divide-y divide-[color:var(--border-1)] overflow-hidden border"
              style={{ borderColor: "var(--border-1)", borderRadius: "var(--r-ctl)" }}
            >
              {call.macros_selecionadas.map((m) => (
                <li key={m.id} className="flex items-start gap-3 px-3 py-2">
                  <span
                    className="num mt-0.5 w-6 text-right font-mono text-xs"
                    style={{ color: "var(--text-3)" }}
                  >
                    #{m.posicao_snapshot}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="text-sm" style={{ color: "var(--text-1)" }}>{m.titulo}</span>
                      <span className="funil-tag">
                        {FASE_LABEL[m.fase] ?? m.fase}
                      </span>
                    </div>
                    <div className="num mt-0.5 font-mono text-xs" style={{ color: "var(--text-3)" }}>
                      {formatarHorarioPrevisto(m.previsto_para_estimado)}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      {/* 10 · ZONA DE RISCO */}
      <section className="mb-8">
        <SecaoTitulo numero="10" titulo="Zona de risco" />
        <div className="card border-danger/40 bg-danger/5 p-5">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="min-w-0">
              <div className="text-sm font-medium text-[color:var(--danger-soft)]">Excluir esta call</div>
              <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                Apaga a call e tudo ligado a ela (grupo registrado, mensagens, macros
                selecionadas). O lead permanece. Útil durante testes. Não dá pra desfazer.
              </p>
            </div>
            <button onClick={handleExcluir} disabled={excluindo} className="btn-danger shrink-0">
              {excluindo ? (
                <>
                  <Loader2 size={16} className="animate-spin" aria-hidden /> Excluindo...
                </>
              ) : (
                <>
                  <Trash2 size={16} strokeWidth={1.75} aria-hidden /> Excluir call
                </>
              )}
            </button>
          </div>
        </div>
      </section>
    </>
  );
}
