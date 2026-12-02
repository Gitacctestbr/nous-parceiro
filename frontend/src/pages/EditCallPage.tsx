import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Info,
  Loader2,
  Lock,
  MessageCircle,
  Pencil,
  Zap,
} from "lucide-react";
import { CloserPicker } from "@/components/CloserPicker";
import { Modal } from "@/components/Modal";
import { api, ApiError } from "@/lib/api";
import {
  FASE_LABEL,
  POSICOES_AUTO_EDICAO,
  autoHorarioPorPosicao,
  horarioPrivadoDoDia,
  m4PelaRegraNova,
  planejar,
  rotuloAuto,
} from "@/lib/cadencia";
import {
  MAX_DIGITOS,
  formatarDiaHora,
  formatarHorarioPrevisto,
  formatarNumeroDisplay,
  isoParaDatetimeLocal,
  LINK_INVALIDO,
  linkValido,
  normalizarLink,
  soDigitos,
} from "@/lib/formato";
import { type Funil } from "@/types/macro";
import { useFunis } from "@/lib/funis";
import type {
  AcaoPlano,
  Call,
  CallEditPayload,
  ItemPlano,
  MacroAgendada,
  MacroSelecionada,
  MacroSugerida,
  PlanoEdicao,
} from "@/types/call";
import type { Closer } from "@/types/closer";
import {
  ESTADO_LEMBRETE_LABEL,
  ESTADOS_LEMBRETE_REFAZIVEIS,
  TIPO_LEMBRETE_LABEL,
  type EstadoLembretes,
  type LembretePrivado,
} from "@/types/lembrete";

/** Rótulo + cor de cada ação do plano. É o vocabulário que o gestor lê. */
const ACAO_INFO: Record<AcaoPlano, { rotulo: string; classe: string }> = {
  ja_saiu: { rotulo: "já saiu", classe: "chip chip-mut" },
  encerrada: { rotulo: "encerrada antes", classe: "chip chip-mut" },
  intocada: { rotulo: "não muda", classe: "chip chip-mut" },
  reprogramada: { rotulo: "novo horário", classe: "chip chip-violet" },
  texto_atualizado: { rotulo: "texto novo", classe: "chip chip-violet" },
  nova: { rotulo: "entra na fila", classe: "chip chip-ok" },
  cancelada_agora: { rotulo: "vai ser cancelada", classe: "chip chip-danger" },
  registro_manual: { rotulo: "só histórico", classe: "chip chip-mut" },
  nao_cabe: { rotulo: "não cabe", classe: "chip chip-danger" },
};

/** Estados de macro_agendada que a edição não pode tocar (já saíram de verdade). */
const ESTADOS_TRAVADOS = new Set(["enviada", "enviada_manual"]);

/**
 * Estados cujo desfecho JÁ foi decidido e não é envio. A tela nunca marca
 * essas: remarcar aqui faria o backend recriar a mensagem, e uma macro que o
 * gestor cancelou na mão voltaria a sair no grupo.
 */
const ESTADOS_ENCERRADOS = new Set(["cancelada", "falhou", "descartada"]);

const ROTULO_ENCERRADA: Record<string, string> = {
  cancelada: "você cancelou",
  falhou: "falhou no envio",
  descartada: "descartada",
};

function SecaoLabel({ numero, nome }: { numero: string; nome: string }) {
  return (
    <div>
      <div className="label-tech">
        {numero} · {nome}
      </div>
      <div className="hr-glow mb-4 mt-1.5" aria-hidden />
    </div>
  );
}

export function EditCallPage() {
  const funis = useFunis();
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [busca] = useSearchParams();
  /** Veio do botão "mudar data e hora" da tela da call: já abre no campo certo. */
  const focoNaData = busca.get("foco") === "data";

  const [call, setCall] = useState<Call | null>(null);
  const [agendadas, setAgendadas] = useState<MacroAgendada[]>([]);
  const [carregando, setCarregando] = useState(true);
  const [erroCarga, setErroCarga] = useState<string | null>(null);

  // Campos editáveis
  const [nome, setNome] = useState("");
  const [numero, setNumero] = useState("");
  const [closer, setCloser] = useState<Closer | null>(null);
  const [dataHora, setDataHora] = useState("");
  /**
   * O que está sendo DIGITADO no campo de data. O campo dispara a cada dígito
   * (dia "2" antes de virar "27", hora "1" antes de "10"), e reprogramar as
   * mensagens a cada tecla passava por datas no passado e bagunçava os
   * horários. Só vira `dataHora` (o que vale) ao sair do campo ou conferir.
   */
  const [dataHoraInput, setDataHoraInput] = useState("");
  const [funil, setFunil] = useState<Funil>("outbound");
  const [funilTextoLivre, setFunilTextoLivre] = useState("");
  const [contexto, setContexto] = useState("");
  const [linkCall, setLinkCall] = useState("");
  const [observacao, setObservacao] = useState("");
  const [nomeGrupo, setNomeGrupo] = useState("");

  const [catalogo, setCatalogo] = useState<MacroSugerida[]>([]);
  const [marcadas, setMarcadas] = useState<Set<string>>(new Set());
  const [horarios, setHorarios] = useState<Record<string, string>>({});
  /** Macros que o gestor já mandou pelo celular: entram só no histórico. */
  const [jaEnviadas, setJaEnviadas] = useState<Set<string>>(new Set());
  /** Título das macros salvas, pra conseguir mostrar até as que sumiram do catálogo. */
  const [titulosSalvos, setTitulosSalvos] = useState<Record<string, string>>({});

  const [plano, setPlano] = useState<PlanoEdicao | null>(null);
  const [modalAberto, setModalAberto] = useState(false);
  const [conferindo, setConferindo] = useState(false);
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [confirmados, setConfirmados] = useState<Set<string>>(new Set());
  const [motivo, setMotivo] = useState("");
  /** Lista de mensagens não carregou (rede): nunca tratar como "funil vazio". */
  const [erroCatalogo, setErroCatalogo] = useState(false);
  const [catalogoPronto, setCatalogoPronto] = useState(false);
  const [tentativaCatalogo, setTentativaCatalogo] = useState(0);
  /** Call pausada: o gestor escolhe, sem default, se os envios voltam ao salvar. */
  const [retomar, setRetomar] = useState<"sim" | "nao" | null>(null);
  /** Recado dentro do resumo (ex.: a fila mudou e o resumo foi refeito). */
  const [recadoPlano, setRecadoPlano] = useState<string | null>(null);
  /** Alguma coisa foi mexida e ainda não foi salva. */
  const [sujo, setSujo] = useState(false);
  // Lembretes no privado (22/10/2026): só leitura aqui. Quem refaz é o
  // backend, quando a data muda. null = não deu pra ler (a edição segue igual).
  const [lembretes, setLembretes] = useState<LembretePrivado[] | null>(null);
  const [estadoLembretes, setEstadoLembretes] = useState<EstadoLembretes | null>(null);

  /** Data que vale agora, legível de dentro de efeitos sem virar dependência. */
  const dataHoraRef = useRef<string>("");
  /**
   * Horário exato (ISO, com segundos) de cada mensagem como está na fila. O
   * campo da tela corta nos minutos; mandar o valor cortado faria o servidor
   * enxergar "horário novo" em mensagem que ninguém tocou.
   */
  const isoOriginal = useRef<Record<string, string>>({});
  /** Último funil cuja seleção já foi reconciliada. Trocar o funil precisa
   *  esperar o catálogo NOVO chegar, senão a reconciliação usaria a lista
   *  velha e deixaria a tela sem nada marcado com um payload invisível. */
  const funilReconciliado = useRef<Funil | null>(null);

  const exigeTextoLivre = funil === "mkt" || funil === "outro";
  const estadoPorMacro = new Map(agendadas.map((m) => [m.macro_catalogo_id, m.estado]));
  /** Macros que o robô cortou pela data antiga (e não têm outra linha viva). */
  const cortadasPeloRobo = new Set(
    agendadas.filter((m) => m.corte_automatico).map((m) => m.macro_catalogo_id),
  );
  agendadas
    .filter((m) => !m.corte_automatico)
    .forEach((m) => cortadasPeloRobo.delete(m.macro_catalogo_id));

  // ── carga inicial (uma vez, SEM polling) ──────────────────────────────
  // A CallDetailPage tem 4 pollings concorrentes; um deles trocaria a base do
  // formulário embaixo do usuário enquanto ele digita. Aqui não há nenhum.
  useEffect(() => {
    if (!id) return;
    let cancelado = false;
    setCarregando(true);
    Promise.all([api.detalharCall(id), api.listarMacrosAgendadas(id)])
      .then(([c, ags]) => {
        if (cancelado) return;
        setCall(c);
        setAgendadas(ags);
        setNome(c.lead.nome);
        setNumero(soDigitos(c.lead.numero_whatsapp));
        setCloser(c.closer);
        setDataHora(isoParaDatetimeLocal(c.data_hora));
        setDataHoraInput(isoParaDatetimeLocal(c.data_hora));
        dataHoraRef.current = isoParaDatetimeLocal(c.data_hora);
        setFunil(c.funil);
        setFunilTextoLivre(c.funil_texto_livre ?? "");
        setContexto(c.contexto);
        setLinkCall(c.link_call ?? "");
        setObservacao(c.lead.observacao ?? "");
        setNomeGrupo(c.nome_grupo ?? "");
        funilReconciliado.current = c.funil;
        // Reconcilia a seleção a partir do que está salvo (não da sugestão).
        // Macro cujo desfecho já foi decidido e não é envio (você cancelou, ou
        // falhou) NÃO volta marcada: marcá-la aqui faria o backend recriar a
        // mensagem e ela sairia no grupo.
        // Exceção (16/11/2026): corte que o ROBÔ fez por causa da data antiga
        // continua marcado. Se a data mudar, o servidor traz a mensagem de
        // volta; se não mudar, ela segue encerrada e nada acontece.
        const encerradas = new Set(
          ags
            .filter((a) => ESTADOS_ENCERRADOS.has(a.estado) && !a.corte_automatico)
            .map((a) => a.macro_catalogo_id),
        );
        const vivas = ags.filter((a) => !ESTADOS_ENCERRADOS.has(a.estado));
        vivas.forEach((a) => encerradas.delete(a.macro_catalogo_id));
        setMarcadas(
          new Set(
            c.macros_selecionadas
              .map((s: MacroSelecionada) => s.macro_catalogo_id)
              .filter((mid: string) => !encerradas.has(mid)),
          ),
        );
        setJaEnviadas(
          new Set(
            c.macros_selecionadas
              .filter((s: MacroSelecionada) => s.ja_enviada_manual)
              .map((s: MacroSelecionada) => s.macro_catalogo_id),
          ),
        );
        const hor: Record<string, string> = {};
        const tit: Record<string, string> = {};
        // O horário que vale é o da FILA (o que o robô vai cumprir), não o da
        // seleção: quando o lead entra no grupo o Nous reorganiza a fila e a
        // seleção fica com o horário velho. Abrir a tela com o velho fazia a
        // prévia acusar mudança que ninguém fez, ou travar o salvar com
        // "horário já vencido" só por trocar o link (16/11/2026).
        const naFila = new Map(
          ags.filter((a) => a.estado === "pendente").map((a) => [a.macro_catalogo_id, a.previsto_para]),
        );
        const originais: Record<string, string> = {};
        c.macros_selecionadas.forEach((s: MacroSelecionada) => {
          const iso = naFila.get(s.macro_catalogo_id) ?? s.previsto_para_estimado;
          hor[s.macro_catalogo_id] = isoParaDatetimeLocal(iso);
          if (iso) originais[s.macro_catalogo_id] = iso;
          tit[s.macro_catalogo_id] = s.titulo;
        });
        isoOriginal.current = originais;
        setHorarios(hor);
        setTitulosSalvos(tit);
      })
      .catch((e) => {
        if (!cancelado) setErroCarga(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelado) setCarregando(false);
      });
    return () => {
      cancelado = true;
    };
  }, [id]);

  // ── lembretes no privado (uma vez, separado: falhar aqui não trava a edição)
  useEffect(() => {
    if (!id) return;
    let cancelado = false;
    api
      .listarLembretes(id)
      .then((ls) => {
        if (!cancelado) setLembretes(ls);
      })
      .catch(() => {
        if (!cancelado) setLembretes(null);
      });
    api
      .estadoLembretes()
      .then((e) => {
        if (!cancelado) setEstadoLembretes(e);
      })
      .catch(() => {
        if (!cancelado) setEstadoLembretes(null);
      });
    return () => {
      cancelado = true;
    };
  }, [id]);

  /**
   * Horário do privado do dia na data nova, SÓ se ele vai sair de verdade
   * (chave ligada, fora do modo teste, freio solto e o lembrete do dia ainda
   * refazível). É o que decide se a macro 4 vai pra "privado + 2h" (regra
   * nova) ou fica na regra antiga, igual ao backend na entrada do lead.
   */
  function privadoDoDiaPara(dataHoraLocal: string): string | null {
    const e = estadoLembretes;
    if (!e || !e.ativo || e.modo_teste || e.freio.ligado) return null;
    const dia = lembretes?.find((l) => l.tipo === "dia");
    if (dia && !ESTADOS_LEMBRETE_REFAZIVEIS.has(dia.estado)) return null;
    const call = new Date(dataHoraLocal);
    if (Number.isNaN(call.getTime())) return null;
    return horarioPrivadoDoDia(call, new Date());
  }

  function autoHorario(posicao: number, dataHoraLocal: string): string | null {
    if (!POSICOES_AUTO_EDICAO.has(posicao)) return null;
    return autoHorarioPorPosicao(posicao, dataHoraLocal, {
      horarioPrivadoDia: posicao === 4 ? privadoDoDiaPara(dataHoraLocal) : null,
    });
  }

  // ── catálogo do funil + reconciliação quando o funil TROCA ────────────
  // A reconciliação acontece DENTRO do .then, com o catálogo novo em mãos.
  // Fazê-la num efeito separado (olhando um ref) usaria a lista do funil
  // anterior: a tela ficaria sem nada marcado e o payload levaria macros que
  // não aparecem em lugar nenhum, deixando a edição impossível de salvar.
  // Depende só do FUNIL (a lista de mensagens não muda com a data): buscar de
  // novo a cada tecla da data era uma chance a mais de falhar à toa.
  const callId = call?.id;
  useEffect(() => {
    if (!callId) return;
    const dataAtual = dataHoraRef.current;
    const d = new Date(dataAtual);
    if (!dataAtual || Number.isNaN(d.getTime())) return;
    let cancelado = false;
    setErroCatalogo(false);
    api
      .macrosSugeridas(funil, d.toISOString())
      .then((resp) => {
        if (cancelado) return;
        setCatalogo(resp.macros);
        setCatalogoPronto(true);
        if (funilReconciliado.current === funil) return;
        funilReconciliado.current = funil;
        const novo = new Set(
          resp.macros.filter((m) => m.sugerido_ativo).map((m) => m.macro_catalogo_id),
        );
        setMarcadas(novo);
        setJaEnviadas(new Set());
        const hor: Record<string, string> = {};
        const tit: Record<string, string> = {};
        resp.macros.forEach((m) => {
          hor[m.macro_catalogo_id] =
            autoHorario(m.posicao, dataHoraRef.current) ??
            isoParaDatetimeLocal(m.previsto_para_estimado);
          tit[m.macro_catalogo_id] = m.titulo;
        });
        isoOriginal.current = {};
        setHorarios(hor);
        setTitulosSalvos((prev) => ({ ...prev, ...tit }));
      })
      .catch(() => {
        // NUNCA zerar a lista aqui: com a lista vazia a tela dizia que todas as
        // mensagens tinham sido arquivadas e mandava desmarcar (o que cancelaria
        // a cadência inteira). Falha de rede vira aviso com "tentar de novo".
        if (!cancelado) setErroCatalogo(true);
      });
    return () => {
      cancelado = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [funil, callId, tentativaCatalogo]);

  /** Horário das macros 2 e 3 pela regra da distância, pra uma data da call. */
  function regra23Em(dataLocal: string): Map<number, string> {
    const dataCall = new Date(dataLocal);
    if (!dataLocal || Number.isNaN(dataCall.getTime())) return new Map();
    return new Map(
      planejar({
        agora: new Date(),
        dataHoraCall: dataCall,
        posicoes: catalogo.map((m) => m.posicao),
        horarioPrivadoDia: privadoDoDiaPara(dataLocal),
      })
        .filter((m) => (m.posicao === 2 || m.posicao === 3) && m.incluida && m.previsto_para)
        .map((m) => [m.posicao, isoParaDatetimeLocal(m.previsto_para)]),
    );
  }

  /**
   * A data da call mudou DE VERDADE (saiu do campo, ou clicou em conferir):
   * reprograma os horários preservando a intenção. Devolve os horários novos
   * pra quem precisa montar o payload na mesma hora, sem esperar o React.
   */
  function aplicarDataNova(nova: string, base: Record<string, string>): Record<string, string> {
    const antiga = dataHora;
    const antes = new Date(antiga);
    const depois = new Date(nova);
    if (!nova || nova === antiga || Number.isNaN(antes.getTime()) || Number.isNaN(depois.getTime())) {
      return base;
    }
    const delta = depois.getTime() - antes.getTime();
    // Macros 2 e 3 pela distância até a call nova, como no cadastro (29/10/2026).
    const pelaDistancia = regra23Em(nova);
    // O que a regra dava pra data ANTIGA: horário igual a isso ainda é
    // automático e segue a regra na data nova; horário diferente foi ajuste
    // do gestor e anda junto com a call, preservando a distância (QA 05/11).
    const pelaDistanciaAntes = regra23Em(antiga);
    const novo: Record<string, string> = {};
    Object.entries(base).forEach(([macroId, valor]) => {
      const item = catalogo.find((m) => m.macro_catalogo_id === macroId);
      const pos = item?.posicao ?? -1;
      const autoNovo = item ? autoHorario(pos, nova) ?? pelaDistancia.get(pos) : null;
      const autoAntigo = item ? autoHorario(pos, antiga) ?? pelaDistanciaAntes.get(pos) : null;
      // Posição que a tela mostra como "automático" (sem campo pra mexer) é
      // SEMPRE recalculada pela regra. Antes a macro 4 podia andar "junto com a
      // call" e cair de madrugada sem ter onde corrigir (16/11/2026).
      const sempreAuto = POSICOES_AUTO_EDICAO.has(pos);
      const aindaAutomatico = sempreAuto || !valor || !autoAntigo || valor === autoAntigo;
      if (autoNovo && aindaAutomatico) {
        novo[macroId] = autoNovo;
      } else if (valor) {
        const d = new Date(new Date(valor).getTime() + delta);
        novo[macroId] = isoParaDatetimeLocal(d.toISOString());
      } else {
        novo[macroId] = valor;
      }
    });
    dataHoraRef.current = nova;
    setDataHora(nova);
    setHorarios(novo);
    setSujo(true);
    return novo;
  }

  /** Data digitada por completo e válida? (ano com 5 dígitos vira data inválida) */
  function dataDigitadaValida(v: string): boolean {
    if (!v) return false;
    const d = new Date(v);
    return !Number.isNaN(d.getTime()) && d.getFullYear() <= 2099;
  }

  function aoSairDaData() {
    if (dataDigitadaValida(dataHoraInput)) aplicarDataNova(dataHoraInput, horarios);
  }

  function toggleMacro(macroId: string) {
    if (ESTADOS_TRAVADOS.has(estadoPorMacro.get(macroId) ?? "")) return;
    setMarcadas((prev) => {
      const novo = new Set(prev);
      if (novo.has(macroId)) novo.delete(macroId);
      else {
        novo.add(macroId);
        const item = catalogo.find((m) => m.macro_catalogo_id === macroId);
        if (item && !horarios[macroId]) {
          // Pela regra na data que vale AGORA. A estimativa do catálogo foi
          // calculada pra data com que a tela abriu, e depois de mudar a data
          // ela ficaria dias fora do lugar.
          const auto = autoHorario(item.posicao, dataHora) ?? regra23Em(dataHora).get(item.posicao);
          const mesmaData = !call || dataHora === isoParaDatetimeLocal(call.data_hora);
          setHorarios((h) => ({
            ...h,
            [macroId]: auto ?? (mesmaData ? isoParaDatetimeLocal(item.previsto_para_estimado) : ""),
          }));
        }
      }
      return novo;
    });
  }

  function montarPayload(
    data: string = dataHora,
    hor: Record<string, string> = horarios,
  ): CallEditPayload {
    const horarioDe = (macroId: string): string | null => {
      const v = hor[macroId];
      if (!v) return null;
      // Não mexeu: devolve o horário exato da fila (com os segundos).
      const original = isoOriginal.current[macroId];
      if (original && isoParaDatetimeLocal(original) === v) return original;
      return new Date(v).toISOString();
    };
    return {
      lead: { nome: nome.trim(), numero_whatsapp: numero },
      closer_id: closer?.id,
      data_hora: data ? new Date(data).toISOString() : undefined,
      funil,
      funil_texto_livre: exigeTextoLivre ? funilTextoLivre.trim() : null,
      contexto: contexto.trim(),
      link_call: normalizarLink(linkCall) || null,
      observacao: observacao.trim() || null,
      nome_grupo: nomeGrupo.trim() || null,
      macros_selecionadas: [...marcadas].map((macroId) => ({
        macro_catalogo_id: macroId,
        previsto_para: horarioDe(macroId),
        // Reenviar a flag é obrigatório: omiti-la faria a mensagem que você já
        // mandou pelo celular ser agendada de novo pro grupo.
        ja_enviada_manual: jaEnviadas.has(macroId),
        ancora: "relativa" as const,
      })),
    };
  }

  /** Payload exatamente como foi conferido: o salvar manda ESTE, não remonta. */
  const payloadConferido = useRef<CallEditPayload | null>(null);

  async function pedirPrevia(payload: CallEditPayload): Promise<boolean> {
    if (!id) return false;
    const p = await api.previaEdicaoCall(id, payload);
    payloadConferido.current = payload;
    setPlano(p);
    setConfirmados(new Set());
    return true;
  }

  async function conferir(e: FormEvent) {
    e.preventDefault();
    if (!id) return;
    setErro(null);
    if (!dataDigitadaValida(dataHoraInput)) {
      setErro("Preencha a data e a hora da call por completo (dia, mês, ano, hora e minuto).");
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    const link = normalizarLink(linkCall);
    if (link && !linkValido(link)) {
      setErro(LINK_INVALIDO);
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    if (erroCatalogo || !catalogoPronto) {
      setErro("A lista de mensagens ainda não carregou. Espere um instante ou clique em tentar de novo, mais abaixo.");
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    // Enter dentro do campo de data confere sem sair do campo: aplica a data aqui.
    const hor = dataHoraInput !== dataHora ? aplicarDataNova(dataHoraInput, horarios) : horarios;
    setConferindo(true);
    try {
      setRecadoPlano(null);
      await pedirPrevia(montarPayload(dataHoraInput, hor));
      setModalAberto(true);
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : String(err));
      window.scrollTo({ top: 0, behavior: "smooth" });
    } finally {
      setConferindo(false);
    }
  }

  async function salvar() {
    if (!id || !plano || !payloadConferido.current) return;
    setSalvando(true);
    setErro(null);
    try {
      const resultado = await api.editarCall(id, {
        ...payloadConferido.current,
        plano_token: plano.plano_token,
        avisos_confirmados: [...confirmados],
        motivo: motivo.trim() || undefined,
        origem: "ui",
        retomar_envios: retomar === "sim",
      });
      setSujo(false);
      const pausadaAinda = !!resultado.call.envios_pausados_em;
      const ap = resultado.aplicado ?? {};
      const partes = [
        `Alterações salvas. A call está marcada pra ${formatarDiaHora(resultado.call.data_hora)}.`,
        ap.reprogramadas ? `${ap.reprogramadas} mensagem(ns) reprogramada(s).` : "",
        ap.novas ? `${ap.novas} mensagem(ns) nova(s) na fila.` : "",
        ap.canceladas ? `${ap.canceladas} mensagem(ns) cancelada(s).` : "",
        retomar === "sim" && !pausadaAinda ? "Envios religados." : "",
        pausadaAinda ? "Atenção, os envios desta call continuam PAUSADOS." : "",
      ].filter(Boolean);
      navigate(`/calls/${id}`, { state: { salvo: partes.join(" ") } });
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : String(err);
      const avisoNovo = err instanceof ApiError && err.status === 422 && msg.includes("aviso importante");
      if (err instanceof ApiError && (err.status === 409 || avisoNovo)) {
        // A fila mudou entre conferir e confirmar (uma mensagem saiu, por
        // exemplo). Em vez de fechar tudo e mandar recomeçar, refaz o resumo
        // aqui mesmo: NADA foi salvo, e ele confere de novo o que vale agora.
        try {
          await pedirPrevia(payloadConferido.current);
          setRecadoPlano(
            msg.includes("robô")
              ? "Nada foi salvo ainda. O robô estava enviando uma mensagem desta call bem na hora. " +
                  "Atualizei o resumo abaixo. Confira de novo e confirme."
              : "Nada foi salvo ainda. A programação desta call mudou enquanto você conferia. " +
                  "Atualizei o resumo abaixo. Confira de novo e confirme.",
          );
          return;
        } catch {
          // cai no caminho padrão abaixo
        }
      }
      // Só afirma "nada foi salvo" quando o servidor RECUSOU (4xx). Sem
      // resposta (rede, 5xx) não dá pra saber, e a frase do api.ts já diz isso.
      const recusou = err instanceof ApiError && err.status >= 400 && err.status < 500;
      setErro(recusou ? `Nada foi salvo. ${msg}` : msg);
      setModalAberto(false);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } finally {
      setSalvando(false);
    }
  }

  // Sair da página (F5, fechar aba) com alteração não salva: o navegador pergunta.
  useEffect(() => {
    if (!sujo) return;
    const aviso = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", aviso);
    return () => window.removeEventListener("beforeunload", aviso);
  }, [sujo]);

  if (carregando) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm" style={{ color: "var(--text-3)" }}>
        <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
        Carregando a call...
      </div>
    );
  }

  if (erroCarga || !call) {
    return (
      <div className="mx-auto max-w-2xl p-6">
        <div
          className="flex items-start gap-2 rounded-lg border p-4 text-sm"
          style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)", color: "var(--danger-soft)" }}
        >
          <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span>Não consegui carregar essa call: {erroCarga ?? "não encontrada"}</span>
        </div>
        <Link to="/calls" className="btn-ghost mt-4 inline-flex">
          <ArrowLeft size={14} strokeWidth={1.75} aria-hidden />
          voltar
        </Link>
      </div>
    );
  }

  const avisosPendentes =
    plano?.avisos.filter((a) => a.exige_confirmacao && !confirmados.has(a.codigo)) ?? [];
  // Pausa vista AGORA pelo servidor (aviso da prévia), não só a da carga: a
  // call pode ter sido pausada em outra aba depois que esta tela abriu.
  const callPausada =
    !!call.envios_pausados_em || !!plano?.avisos.some((a) => a.codigo === "envios_pausados");
  const faltaEscolherPausa = callPausada && retomar === null;
  const temOQueSalvar = !!plano && (plano.tem_efeito || (callPausada && retomar === "sim"));
  const podeConfirmar =
    !!plano && plano.pode_salvar && temOQueSalvar && avisosPendentes.length === 0 && !faltaEscolherPausa;
  /** Por que o botão de confirmar está apagado (frase curta ao lado dele). */
  const motivoTravado = !plano
    ? null
    : !plano.pode_salvar
      ? "Tem um problema pra arrumar antes (veja no topo do resumo)."
      : faltaEscolherPausa
        ? "Escolha se os envios voltam ou continuam pausados."
        : avisosPendentes.length > 0
          ? "Marque os avisos em \"Preciso de você\"."
          : !temOQueSalvar
            ? "Nada mudou, não há o que salvar."
            : null;

  // Macro que está na seleção salva mas sumiu do catálogo (arquivada depois do
  // cadastro). Sem renderizar aqui ela iria no payload sem aparecer na tela, e
  // o backend recusaria com "macro arquivada" sem que houvesse o que desmarcar.
  const idsDoCatalogo = new Set(catalogo.map((m) => m.macro_catalogo_id));
  const foraDoCatalogo =
    catalogoPronto && !erroCatalogo ? [...marcadas].filter((mid) => !idsDoCatalogo.has(mid)) : [];

  // Mudou a data: o backend refaz os lembretes no privado que ainda não saíram
  // (pendente, esperando a entrada ou "não sai"). Os que saíram, foram
  // cancelados ou falharam ficam como estão (histórico ou decisão sua).
  const dataMudou = !!dataHora && dataHora !== isoParaDatetimeLocal(call.data_hora);
  // Privado do dia sai e a regra nova deixaria a macro 4 de fora (call cedo, o
  // privado já leva o "tudo pronto"): a edição mantém a 4 e só avisa.
  const privadoNaData = dataHora ? privadoDoDiaPara(dataHora) : null;
  const m4ForaPelaRegra =
    !!privadoNaData && !m4PelaRegraNova(new Date(dataHora), { horarioPrivadoDia: privadoNaData });
  const avisoLembretes = dataMudou ? (
    <div
      className="flex items-start gap-2 rounded-lg border p-3 text-sm"
      style={{ borderColor: "var(--border-2)", background: "var(--glass-2)", color: "var(--text-2)" }}
    >
      <MessageCircle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-1.5">
        <p>
          Os lembretes no privado que ainda não saíram vão ser refeitos pela data nova
          quando você confirmar. Os que já saíram, que você cancelou ou que falharam
          ficam como estão.
        </p>
        {lembretes && lembretes.length > 0 && (
          <ul className="space-y-0.5 text-xs" style={{ color: "var(--text-3)" }}>
            {lembretes.map((l) => (
              <li key={l.id}>
                {TIPO_LEMBRETE_LABEL[l.tipo]} · {ESTADO_LEMBRETE_LABEL[l.estado].toLowerCase()}
                {l.previsto_para ? ` · ${formatarDiaHora(l.previsto_para)}` : ""}
                {ESTADOS_LEMBRETE_REFAZIVEIS.has(l.estado) ? " · vai ser refeito" : " · fica como está"}
              </li>
            ))}
          </ul>
        )}
        {lembretes && lembretes.length === 0 && (
          <p className="text-xs" style={{ color: "var(--text-3)" }}>
            Esta call ainda não tem lembretes. Eles nascem pela data nova.
          </p>
        )}
      </div>
    </div>
  ) : null;

  return (
    <div className="mx-auto max-w-3xl space-y-5 p-4 sm:p-6">
      <div>
        <Link to={`/calls/${call.id}`} className="btn-ghost mb-3 inline-flex">
          <ArrowLeft size={14} strokeWidth={1.75} aria-hidden />
          voltar pra call
        </Link>
        <h1 className="page-title flex items-center gap-3">
          <span className="icon-btn pointer-events-none shrink-0" aria-hidden>
            <Pencil size={18} strokeWidth={1.75} />
          </span>
          Editar call
        </h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-3)" }}>
          Nada é salvo direto. Você mexe no que quiser, confere o que vai mudar em cada
          mensagem, e só então confirma.
        </p>
      </div>

      {erro && (
        <div
          className="flex items-start gap-2 rounded-lg border p-3 text-sm"
          style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)", color: "var(--danger-soft)" }}
        >
          <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span>{erro}</span>
        </div>
      )}

      {callPausada && (
        <div
          className="flex items-start gap-2 rounded-lg border p-3 text-sm"
          style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
        >
          <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            Os envios desta call estão pausados. Enquanto estiverem pausados nenhuma
            mensagem sai, nem as que você reprogramar aqui. Na hora de confirmar você
            escolhe se eles voltam.
          </span>
        </div>
      )}

      <form onSubmit={conferir} onChange={() => setSujo(true)} className="space-y-5">
        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="01" nome="Lead e closer" />
          <div className="space-y-4">
            <div>
              <label className="label mb-1.5">Nome do lead</label>
              <input
                value={nome}
                onChange={(e) => setNome(e.target.value)}
                className="input w-full"
                required
              />
            </div>
            <div>
              <label className="label mb-1.5">WhatsApp do lead</label>
              <input
                value={formatarNumeroDisplay(numero)}
                onChange={(e) => setNumero(soDigitos(e.target.value).slice(0, MAX_DIGITOS))}
                className="input w-full font-mono"
                inputMode="numeric"
                required
              />
              {call.grupo && numero !== soDigitos(call.lead.numero_whatsapp) && (
                <p className="mt-1.5 text-xs" style={{ color: "var(--warn-soft)" }}>
                  O grupo já existe com o número antigo. Trocar aqui não mexe em quem está
                  dentro do grupo.
                </p>
              )}
            </div>
            <div>
              <label className="label mb-1.5">Closer</label>
              <CloserPicker selecionado={closer} onSelecionar={setCloser} />
            </div>
            <div>
              <label className="label mb-1.5">
                Observação do lead <span>(opcional)</span>
              </label>
              <textarea
                value={observacao}
                onChange={(e) => setObservacao(e.target.value)}
                rows={2}
                className="input w-full"
              />
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="02" nome="Quando e por onde" />
          <div className="space-y-4">
            <div>
              <label className="label mb-1.5">Data e hora da call</label>
              <input
                type="datetime-local"
                id="ec-data"
                value={dataHoraInput}
                onChange={(e) => setDataHoraInput(e.target.value)}
                onBlur={aoSairDaData}
                max="2099-12-31T23:59"
                autoFocus={focoNaData}
                className="input w-full font-mono sm:w-64"
                required
              />
              <p className="mt-1.5 text-xs" style={{ color: "var(--text-3)" }}>
                Mudou a data ou a hora? As mensagens que ainda não saíram são
                reprogramadas e reescritas com a data nova. Você confere tudo antes de
                salvar.
              </p>
              {avisoLembretes && <div className="mt-3">{avisoLembretes}</div>}
            </div>
            <div>
              <label className="label mb-1.5">Funil</label>
              <select
                value={funil}
                onChange={(e) => setFunil(e.target.value as Funil)}
                className="input w-full sm:w-64"
              >
                {funis.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
              {funil !== call.funil && (
                <p className="mt-1.5 text-xs" style={{ color: "var(--warn-soft)" }}>
                  Trocar o funil troca o catálogo de mensagens. Confira a seleção abaixo.
                </p>
              )}
            </div>
            {exigeTextoLivre && (
              <div>
                <label className="label mb-1.5">Descrição do funil</label>
                <input
                  value={funilTextoLivre}
                  onChange={(e) => setFunilTextoLivre(e.target.value)}
                  className="input w-full"
                  required
                />
              </div>
            )}
            <div>
              <label className="label mb-1.5">Link da call</label>
              <input
                value={linkCall}
                onChange={(e) => setLinkCall(e.target.value)}
                onBlur={() => setLinkCall((v) => normalizarLink(v))}
                placeholder="meet.google.com/..."
                inputMode="url"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className="input w-full font-mono text-sm"
              />
            </div>
            <div>
              <label className="label mb-1.5">Contexto</label>
              <textarea
                value={contexto}
                onChange={(e) => setContexto(e.target.value)}
                rows={3}
                className="input w-full"
                required
              />
            </div>
            <div>
              <label className="label mb-1.5">Nome do grupo</label>
              <input
                value={nomeGrupo}
                onChange={(e) => setNomeGrupo(e.target.value)}
                className="input w-full"
              />
              {call.grupo && (
                <p className="mt-1.5 text-xs" style={{ color: "var(--text-3)" }}>
                  O grupo já foi criado no WhatsApp: mudar o nome aqui vale só pro registro
                  no Nous, não renomeia o grupo no celular.
                </p>
              )}
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="03" nome="Mensagens da cadência" />
          <div className="space-y-3">
            <p className="text-xs" style={{ color: "var(--text-3)" }}>
              Desmarque o que não deve sair. Mensagem que já foi enviada aparece com
              cadeado: não dá pra desfazer o que o lead já recebeu.
            </p>
            {erroCatalogo && (
              <div
                className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm"
                style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
              >
                <span>Não consegui carregar a lista de mensagens. Nada foi alterado.</span>
                <button
                  type="button"
                  className="btn-ghost px-3 py-1 text-sm"
                  onClick={() => setTentativaCatalogo((n) => n + 1)}
                >
                  tentar de novo
                </button>
              </div>
            )}
            {catalogoPronto && !erroCatalogo && catalogo.length === 0 && (
              <div
                className="rounded-lg border p-3 text-sm"
                style={{ borderColor: "var(--border-1)", background: "var(--glass-2)", color: "var(--text-2)" }}
              >
                Nenhuma macro ativa nesse funil.
              </div>
            )}
            <div className="space-y-2">
              {catalogo.map((m) => {
                const estado = estadoPorMacro.get(m.macro_catalogo_id);
                const travada = ESTADOS_TRAVADOS.has(estado ?? "");
                const encerrada = ESTADOS_ENCERRADOS.has(estado ?? "");
                const marcada = marcadas.has(m.macro_catalogo_id) || travada;
                const jaEnviei = jaEnviadas.has(m.macro_catalogo_id);
                const ehAuto = POSICOES_AUTO_EDICAO.has(m.posicao);
                const cortada = encerrada && cortadasPeloRobo.has(m.macro_catalogo_id);
                return (
                  <div
                    key={m.macro_catalogo_id}
                    className={`rounded-lg border p-3 transition duration-150${travada ? " opacity-80" : ""}`}
                    style={
                      !travada && marcada
                        ? { borderColor: "var(--border-2)", background: "var(--glass-2)" }
                        : { borderColor: "var(--border-1)", background: "var(--bg-1)" }
                    }
                  >
                    <label
                      className={`flex items-start gap-3 ${travada ? "cursor-not-allowed" : "cursor-pointer"}`}
                    >
                      <input
                        type="checkbox"
                        checked={marcada}
                        disabled={travada}
                        onChange={() => toggleMacro(m.macro_catalogo_id)}
                        className="mt-0.5 h-4 w-4 disabled:cursor-not-allowed"
                        style={{ accentColor: "var(--ink)" }}
                      />
                      <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-2">
                        <span className="font-mono text-xs" style={{ color: "var(--text-3)" }}>#{m.posicao}</span>
                        <span
                          className={`text-sm ${marcada ? "font-medium" : ""}`}
                          style={{ color: marcada ? "var(--text-1)" : "var(--text-2)" }}
                        >
                          {m.titulo}
                        </span>
                        <span className="funil-tag">
                          {FASE_LABEL[m.fase] ?? m.fase}
                        </span>
                        {travada && (
                          <span className="badge" style={{ background: "var(--glass-2)", color: "var(--text-2)" }}>
                            <Lock size={12} strokeWidth={1.75} aria-hidden />
                            {estado === "enviada" ? "já saiu" : "registrada como enviada"}
                          </span>
                        )}
                        {!travada && encerrada && (!marcada || cortada) && (
                          <span className="badge" style={{ background: "var(--glass-2)", color: "var(--text-3)" }}>
                            {cortada ? "o robô cortou pela data antiga" : ROTULO_ENCERRADA[estado ?? ""] ?? estado}
                          </span>
                        )}
                        {!travada && jaEnviei && (
                          <span className="badge" style={{ background: "var(--glass-2)", color: "var(--text-2)" }}>
                            <Check size={12} strokeWidth={1.75} style={{ color: "var(--ok-soft)" }} aria-hidden />
                            você já mandou essa
                          </span>
                        )}
                      </span>
                    </label>
                    {!travada && encerrada && cortada && (
                      <p className="mt-1.5 pl-7 text-xs" style={{ color: "var(--text-3)" }}>
                        {dataMudou
                          ? "Com a data nova ela volta pra fila (aparece no resumo como \"entra na fila\"). Desmarque se não quiser."
                          : "Ela só volta pra fila se você mudar a data da call."}
                      </p>
                    )}
                    {!travada && encerrada && !cortada && !marcada && (
                      <p className="mt-1.5 pl-7 text-xs" style={{ color: "var(--text-3)" }}>
                        Essa mensagem foi encerrada antes e não volta pra fila por aqui. Se
                        precisar dela, mande pela tela da call.
                      </p>
                    )}
                    {!travada && marcada && !jaEnviei && m.posicao === 4 && m4ForaPelaRegra && (
                      <p className="mt-1.5 pl-7 text-xs" style={{ color: "var(--warn-soft)" }}>
                        Pela regra nova a macro 4 ficaria de fora, o privado do dia já leva o tudo
                        pronto. Desmarque se não quiser as duas mensagens perto uma da outra.
                      </p>
                    )}
                    {!travada && marcada && !jaEnviei && (
                      <div className="mt-2 space-y-1 pl-7">
                        {ehAuto ? (
                          <span className="badge" style={{ background: "var(--glass-2)", color: "var(--text-2)" }}>
                            <Zap size={14} strokeWidth={1.75} style={{ color: "var(--ink-3)" }} aria-hidden />
                            automático: {rotuloAuto(m.posicao)}
                            {m.posicao !== 1 && horarios[m.macro_catalogo_id]
                              ? ` · ${formatarHorarioPrevisto(new Date(horarios[m.macro_catalogo_id]).toISOString())}`
                              : ""}
                          </span>
                        ) : (
                          <div className="flex flex-wrap items-center gap-2">
                            <label className="whitespace-nowrap text-xs" style={{ color: "var(--text-3)" }}>
                              Disparar em:
                            </label>
                            <input
                              type="datetime-local"
                              max="2099-12-31T23:59"
                              value={horarios[m.macro_catalogo_id] ?? ""}
                              onChange={(e) =>
                                setHorarios((h) => ({
                                  ...h,
                                  [m.macro_catalogo_id]: e.target.value,
                                }))
                              }
                              className="input w-44 py-1 font-mono text-xs"
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}

              {foraDoCatalogo.map((mid) => (
                <div
                  key={mid}
                  className="rounded-lg border p-3"
                  style={{ borderColor: "var(--warn-line)", background: "var(--bg-1)" }}
                >
                  <label className="flex cursor-pointer items-start gap-3">
                    <input
                      type="checkbox"
                      checked
                      onChange={() =>
                        setMarcadas((prev) => {
                          const novo = new Set(prev);
                          novo.delete(mid);
                          return novo;
                        })
                      }
                      className="mt-0.5 h-4 w-4 cursor-pointer" style={{ accentColor: "var(--ink)" }}
                    />
                    <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-2">
                      <span className="text-sm" style={{ color: "var(--text-1)" }}>
                        {titulosSalvos[mid] ?? "mensagem antiga"}
                      </span>
                      <span className="badge" style={{ background: "var(--warn-bg)", color: "var(--warn-soft)" }}>
                        não está mais no catálogo
                      </span>
                    </span>
                  </label>
                  <p className="mt-1.5 pl-7 text-xs" style={{ color: "var(--text-3)" }}>
                    Essa mensagem foi arquivada em Macros depois que a call foi criada.
                    Desmarque pra conseguir salvar a edição.
                  </p>
                </div>
              ))}
            </div>

            {marcadas.size === 0 && (
              <div
                className="flex items-start gap-2 rounded-lg border p-3 text-sm"
                style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
              >
                <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                <span>
                  Nenhuma mensagem marcada. Se salvar assim, todas as mensagens que ainda
                  não saíram vão ser canceladas e o lead não recebe mais nada desta call.
                </span>
              </div>
            )}
          </div>
        </section>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <Link to={`/calls/${call.id}`} className="btn-ghost justify-center">
            cancelar
          </Link>
          <div className="flex flex-col items-stretch gap-1.5 sm:items-end">
            <button type="submit" disabled={conferindo} className="btn-primary justify-center">
              {conferindo ? (
                <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
              ) : (
                <Check size={16} strokeWidth={1.75} aria-hidden />
              )}
              conferir e salvar
            </button>
            <span className="text-xs" style={{ color: sujo ? "var(--warn-soft)" : "var(--text-3)" }}>
              {sujo
                ? "Alterações ainda NÃO salvas. Falta conferir e confirmar."
                : "Nada é salvo antes de você confirmar no resumo."}
            </span>
          </div>
        </div>
      </form>

      <Modal
        open={modalAberto}
        onClose={() => setModalAberto(false)}
        title="Confira antes de salvar"
        travarOverlay
      >
        {plano && (
          <div className="space-y-5">
            <div
              className="flex items-start gap-2 rounded-lg border p-3 text-sm"
              style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
            >
              <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
              <span>
                {recadoPlano ??
                  "Ainda não salvou. Só vale depois de clicar em \"confirmar e salvar\", no rodapé desta janela."}
              </span>
            </div>

            <p className="text-sm" style={{ color: "var(--text-2)" }}>{plano.resumo}</p>

            {callPausada && (
              <div
                className="space-y-2 rounded-lg border p-3"
                style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)" }}
              >
                <div className="label-tech" style={{ color: "var(--warn-soft)" }}>
                  Esta call está com os envios pausados
                </div>
                <p className="text-sm" style={{ color: "var(--warn-soft)" }}>
                  Pausada, nenhuma mensagem sai, nem as reprogramadas agora. O que você quer?
                </p>
                <label className="flex cursor-pointer items-start gap-2 text-sm" style={{ color: "var(--text-1)" }}>
                  <input
                    type="radio"
                    name="ec-retomar"
                    checked={retomar === "sim"}
                    onChange={() => setRetomar("sim")}
                    className="mt-0.5 h-4 w-4" style={{ accentColor: "var(--ink)" }}
                  />
                  <span>Religar os envios ao salvar (as mensagens saem nos horários do resumo)</span>
                </label>
                <label className="flex cursor-pointer items-start gap-2 text-sm" style={{ color: "var(--text-1)" }}>
                  <input
                    type="radio"
                    name="ec-retomar"
                    checked={retomar === "nao"}
                    onChange={() => setRetomar("nao")}
                    className="mt-0.5 h-4 w-4" style={{ accentColor: "var(--ink)" }}
                  />
                  <span>Continuar pausada (nada sai até eu religar na tela da call)</span>
                </label>
              </div>
            )}

            {plano.bloqueios.length > 0 && (
              <div
                className="space-y-2 rounded-lg border p-3"
                style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)" }}
              >
                <div className="label-tech" style={{ color: "var(--danger-soft)" }}>Precisa arrumar antes</div>
                {plano.bloqueios.map((b, i) => (
                  <div key={i} className="flex items-start gap-2 text-sm" style={{ color: "var(--danger-soft)" }}>
                    <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                    <span>{b}</span>
                  </div>
                ))}
              </div>
            )}

            {avisoLembretes && (
              <div>
                <div className="label-tech mb-2">Lembretes no privado</div>
                {avisoLembretes}
              </div>
            )}

            {plano.campos.length > 0 && (
              <div>
                <div className="label-tech mb-2">Dados da call</div>
                <div className="space-y-1.5">
                  {plano.campos.map((c) => (
                    <div key={c.campo} className="flex flex-wrap items-baseline gap-2 text-sm">
                      <span style={{ color: "var(--text-3)" }}>{c.rotulo}:</span>
                      <span className="line-through" style={{ color: "var(--text-3)" }}>{c.antes || "vazio"}</span>
                      <span style={{ color: "var(--text-3)" }}>→</span>
                      <span className="font-medium" style={{ color: "var(--text-1)" }}>{c.depois || "vazio"}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div>
              <div className="label-tech mb-2">Mensagens</div>
              <div className="space-y-2">
                {plano.macros.map((i: ItemPlano, idx: number) => {
                  const info = ACAO_INFO[i.acao];
                  return (
                    <div
                      key={`${i.macro_catalogo_id}-${idx}`}
                      className="rounded-lg border p-3"
                      style={{ borderColor: "var(--border-1)", background: "var(--bg-1)" }}
                    >
                      <div className="flex flex-wrap items-baseline gap-2">
                        <span className="font-mono text-xs" style={{ color: "var(--text-3)" }}>#{i.posicao}</span>
                        <span className="text-sm" style={{ color: "var(--text-1)" }}>{i.titulo}</span>
                        <span className={info.classe}>{info.rotulo}</span>
                      </div>
                      <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>{i.motivo}</p>
                      {i.acao === "reprogramada" && (
                        <div className="mt-1.5 flex flex-wrap items-baseline gap-2 text-xs">
                          <span className="line-through" style={{ color: "var(--text-3)" }}>
                            {formatarHorarioPrevisto(i.horario_antes)}
                          </span>
                          <span style={{ color: "var(--text-3)" }}>→</span>
                          <span className="num font-mono font-medium" style={{ color: "var(--ink-3)" }}>
                            {formatarHorarioPrevisto(i.horario_depois)}
                          </span>
                        </div>
                      )}
                      {(i.acao === "nova" || i.acao === "texto_atualizado") && i.horario_depois && (
                        <div className="num mt-1.5 font-mono text-xs" style={{ color: "var(--ink-3)" }}>
                          {formatarHorarioPrevisto(i.horario_depois)}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>

            {plano.avisos.some((a) => a.exige_confirmacao) && (
              <div>
                <div className="label-tech mb-2" style={{ color: "var(--warn-soft)" }}>Preciso de você</div>
                <div className="space-y-2">
                  {plano.avisos
                    .filter((a) => a.exige_confirmacao)
                    .map((a) => (
                      <label
                        key={a.codigo}
                        className="flex cursor-pointer items-start gap-2 rounded-lg border p-3 text-sm"
                        style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
                      >
                        <input
                          type="checkbox"
                          checked={confirmados.has(a.codigo)}
                          onChange={() =>
                            setConfirmados((prev) => {
                              const novo = new Set(prev);
                              if (novo.has(a.codigo)) novo.delete(a.codigo);
                              else novo.add(a.codigo);
                              return novo;
                            })
                          }
                          className="mt-0.5 h-4 w-4 cursor-pointer" style={{ accentColor: "var(--ink)" }}
                        />
                        <span>{a.mensagem}</span>
                      </label>
                    ))}
                </div>
              </div>
            )}

            {/* Informativos: contexto útil, sem exigir clique. Aviso que pede
                confirmação em toda edição vira ruído e treina a ignorar. */}
            {plano.avisos.some((a) => !a.exige_confirmacao) && (
              <div>
                <div className="label-tech mb-2">Bom saber</div>
                <div className="space-y-2">
                  {plano.avisos
                    .filter((a) => !a.exige_confirmacao)
                    .map((a) => (
                      <div
                        key={a.codigo}
                        className="flex items-start gap-2 rounded-lg border p-3 text-sm"
                        style={{ borderColor: "var(--border-1)", background: "var(--glass-2)", color: "var(--text-2)" }}
                      >
                        <Info size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                        <span>{a.mensagem}</span>
                      </div>
                    ))}
                </div>
              </div>
            )}

            <div>
              <label className="label mb-1.5">
                Motivo <span>(opcional, fica no histórico)</span>
              </label>
              <input
                value={motivo}
                onChange={(e) => setMotivo(e.target.value)}
                placeholder="ex: lead pediu pra adiar"
                className="input w-full"
              />
            </div>

            {/* Rodapé colado: o botão de salvar fica SEMPRE à vista. Antes ele
                ficava duas telas abaixo e fechar a janela parecia ter salvo. */}
            <div
              className="sticky -bottom-6 -mx-6 -mb-6 flex flex-col gap-2 border-t px-6 py-4 sm:flex-row sm:items-center sm:justify-end"
              style={{ borderColor: "var(--border-1)", background: "var(--bg-1)" }}
            >
              {motivoTravado && (
                <span className="text-xs sm:mr-auto" style={{ color: "var(--warn-soft)" }}>
                  {motivoTravado}
                </span>
              )}
              <button
                type="button"
                onClick={() => setModalAberto(false)}
                className="btn-ghost justify-center whitespace-nowrap"
              >
                voltar sem salvar
              </button>
              <button
                type="button"
                onClick={salvar}
                disabled={!podeConfirmar || salvando}
                className="btn-primary justify-center whitespace-nowrap"
              >
                {salvando ? (
                  <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                ) : (
                  <Check size={16} strokeWidth={1.75} aria-hidden />
                )}
                confirmar e salvar
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
