import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Check,
  Info,
  Link2,
  Loader2,
  MessageCircle,
  Pencil,
  RotateCcw,
  ShieldAlert,
  UserPlus,
  Zap,
} from "lucide-react";
import { CloserPicker } from "@/components/CloserPicker";
import { EditarLeadModal } from "@/components/EditarLeadModal";
import GrupoPicker, { type GrupoEscolhido } from "@/components/GrupoPicker";
import { useChipStatus, minutosOffline } from "@/hooks/useChipStatus";
import { api, ApiError } from "@/lib/api";
import { FASE_LABEL, POSICOES_AUTO, POSICOES_EDITAVEIS } from "@/lib/cadencia";
import {
  MAX_DIGITOS,
  formatarDiaHora,
  formatarHorarioPrevisto,
  formatarNumeroDisplay,
  isoParaDatetimeLocal,
  LINK_INVALIDO,
  linkValido,
  normalizarLink,
  paraInputDatetime,
  soDigitos,
} from "@/lib/formato";
import { type Funil, type Macro } from "@/types/macro";
import { rotuloFunil, useFunis } from "@/lib/funis";
import { TIPO_LEMBRETE_LABEL, type MacroPlano, type PlanoPreview } from "@/types/lembrete";
import type { Closer } from "@/types/closer";
import type { Lead } from "@/types/call";

/** Aviso do plano que fala dos lembretes no privado vai pro bloco deles. */
function ehAvisoDeLembrete(aviso: string): boolean {
  return /lembretes? no privado/i.test(aviso);
}

/** Label numerada de seção (linguagem schematic) + régua glow. */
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

export function NewCallPage() {
  const funis = useFunis();
  const navigate = useNavigate();
  const { status: chipStatus } = useChipStatus();

  const amanha = new Date();
  amanha.setDate(amanha.getDate() + 1);
  amanha.setHours(10, 0, 0, 0);

  // Estado guarda SÓ dígitos (máx 13): o que aparece formatado na tela é
  // exatamente o que vai pro backend. Exibição e estado nunca divergem.
  const [numero, setNumero] = useState("");
  const [nome, setNome] = useState("");
  const [leadEncontrado, setLeadEncontrado] = useState<"novo" | "existente" | "verificando" | null>(null);
  const [leadAtual, setLeadAtual] = useState<Lead | null>(null);
  const [editandoLead, setEditandoLead] = useState(false);
  const [closer, setCloser] = useState<Closer | null>(null);
  const [dataHora, setDataHora] = useState<string>(paraInputDatetime(amanha));
  const [funil, setFunil] = useState<Funil>("outbound");
  const [funilTextoLivre, setFunilTextoLivre] = useState("");
  const [contexto, setContexto] = useState("");
  const [linkCall, setLinkCall] = useState("");
  const [observacao, setObservacao] = useState("");
  const [nomeGrupo, setNomeGrupo] = useState("🔵 {nome_lead} - Consultoria");
  const [fotoFile, setFotoFile] = useState<File | null>(null);
  const [fotoPreview, setFotoPreview] = useState<string | null>(null);
  // "nous": o Nous cria o grupo (fluxo classico). "existente": o gestor ja criou
  // o grupo na mao — escolhe na lista dos grupos do chip (picker) ou cola o
  // link de convite (plano B). O Nous adota o grupo.
  // Default "existente": criar grupo pelo chip foi o que restringiu o numero
  // em 27/05; hoje o gestor cria o grupo na mao e o Nous adota.
  const [modoGrupo, setModoGrupo] = useState<"nous" | "existente">("existente");
  const [grupoEscolhido, setGrupoEscolhido] = useState<GrupoEscolhido | null>(null);
  /** Macros que o gestor JA mandou pelo celular (grupo existente): entram só
   *  no histórico, nunca são reenviadas, não exigem horário. */
  const [jaEnviadas, setJaEnviadas] = useState<Set<string>>(new Set());

  const [funilExigeLink, setFunilExigeLink] = useState(false);
  // Falha ao consultar o backend sobre exige_link: fail-safe (assume que exige).
  const [exigeLinkIndeterminado, setExigeLinkIndeterminado] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  // Plano da call pela regra da distância (POST /api/calls/plano-preview, desde
  // 22/10/2026): horário de cada macro, quem fica de fora e por quê, e os
  // lembretes no privado. É a MESMA conta que o backend faz ao salvar.
  const [plano, setPlano] = useState<PlanoPreview | null>(null);
  const [carregandoPlano, setCarregandoPlano] = useState(false);
  const [erroPlano, setErroPlano] = useState<string | null>(null);
  /** Sobe 1 pra pedir o plano de novo (botão "refazer pela regra"). */
  const [versaoPlano, setVersaoPlano] = useState(0);
  /** Fase de cada macro do funil (só pra etiqueta; o plano não traz). */
  const [fases, setFases] = useState<Record<string, string>>({});
  /** Texto do funil (modelo pronto) de cada macro. Chave = macro_catalogo_id. */
  const [modelos, setModelos] = useState<Record<string, string>>({});
  /** Texto do lembrete no privado ajustado só pra esta call. Chave = tipo (vespera, dia). */
  const [textosLembrete, setTextosLembrete] = useState<Record<string, string>>({});
  /** Texto de macro ajustado só pra esta call. Chave presente = editor aberto. */
  const [textosProprios, setTextosProprios] = useState<Record<string, string>>({});
  const [marcadas, setMarcadas] = useState<Set<string>>(new Set());
  /** Horario escolhido por macro (datetime-local, formato local). Chave = macro_catalogo_id. */
  const [horarios, setHorarios] = useState<Record<string, string>>({});
  /** Macros automáticas (2, 3 e 4) cujo horário o gestor sobrescreveu no "editar". */
  const [editadas, setEditadas] = useState<Set<string>>(new Set());

  const exigeTextoLivre = funil === "mkt" || funil === "outro";

  // Chip real e fora do ar: grupo/convite vao falhar. Aviso, mas NAO bloqueia
  // o submit (decisao conservadora: salvar a call vale, o grupo sai depois).
  const chipCaido = !!(chipStatus && !chipStatus.mock && !chipStatus.conectado);
  const minChipFora = minutosOffline(chipStatus);

  // Quando o funil muda, pergunta pro backend se ele exige link.
  // Em falha de rede: fail-safe, assume exige_link=true e avisa (nunca
  // afirmar que o link e dispensavel sem confirmacao do servidor).
  useEffect(() => {
    let cancelado = false;
    setExigeLinkIndeterminado(false);
    api
      .funilExigeLink(funil)
      .then((r) => {
        if (!cancelado) setFunilExigeLink(r.exige_link);
      })
      .catch(() => {
        if (cancelado) return;
        setFunilExigeLink(true);
        setExigeLinkIndeterminado(true);
      });
    return () => {
      cancelado = true;
    };
  }, [funil]);

  /** Marca o que o plano incluiu e volta todos os horários pro automático. */
  function aplicarPlano(p: PlanoPreview) {
    const novoSet = new Set(p.macros.filter((m) => m.incluida).map((m) => m.macro_catalogo_id));
    setMarcadas(novoSet);
    // "ja enviei" so sobrevive se a macro continua marcada (senao vira
    // orfao e nasceria enviada_manual sem intencao — revisao 2026-07-11)
    setJaEnviadas((je) => new Set([...je].filter((id) => novoSet.has(id))));
    setEditadas(new Set());
    // Pre-preenche com o horario do plano: e o ponto de partida do "editar"
    // (2, 3 e 4) e o valor do campo das posicoes 7+ (estimativa do catalogo).
    const horIniciais: Record<string, string> = {};
    p.macros.forEach((m) => {
      horIniciais[m.macro_catalogo_id] = isoParaDatetimeLocal(m.previsto_para);
    });
    setHorarios(horIniciais);
  }

  // Quando funil ou data muda (ou o gestor pede pra refazer): plano novo
  useEffect(() => {
    if (!dataHora) return;
    const data = new Date(dataHora);
    if (Number.isNaN(data.getTime())) return;
    let cancelado = false;
    setCarregandoPlano(true);
    setErroPlano(null);
    Promise.all([
      api.planoPreview({ data_hora: data.toISOString(), funil }),
      // so a etiqueta de fase depende disso: falhou, a tela segue sem ela
      api.listarMacros({ funil, ativo: true }).catch(() => [] as Macro[]),
    ])
      .then(([p, catalogo]) => {
        if (cancelado) return;
        setPlano(p);
        setFases(Object.fromEntries(catalogo.map((m) => [m.id, m.fase])));
        setModelos(Object.fromEntries(catalogo.map((m) => [m.id, m.template])));
        // trocou de funil: texto ajustado de macro que não existe mais sai
        setTextosProprios((atual) =>
          Object.fromEntries(Object.entries(atual).filter(([id]) => catalogo.some((m) => m.id === id))),
        );
        aplicarPlano(p);
      })
      .catch((e) => {
        if (cancelado) return;
        setPlano(null);
        setMarcadas(new Set());
        setJaEnviadas(new Set());
        setEditadas(new Set());
        setErroPlano(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelado) setCarregandoPlano(false);
      });
    return () => {
      cancelado = true;
    };
  }, [funil, dataHora, versaoPlano]);

  /** Posição da regra (1 a 6) com horário automático que o plano incluiu. */
  function ehAutomatica(m: MacroPlano): boolean {
    return POSICOES_AUTO.has(m.posicao) && m.incluida && !!m.previsto_para;
  }

  /** Vai pro backend SEM horário: ele aplica a regra na hora de salvar. */
  function usaRegra(m: MacroPlano): boolean {
    return ehAutomatica(m) && !editadas.has(m.macro_catalogo_id);
  }

  function editarHorario(m: MacroPlano) {
    setEditadas((prev) => new Set(prev).add(m.macro_catalogo_id));
    setHorarios((h) => ({
      ...h,
      [m.macro_catalogo_id]: h[m.macro_catalogo_id] || isoParaDatetimeLocal(m.previsto_para),
    }));
  }

  function voltarAoAutomatico(m: MacroPlano) {
    setEditadas((prev) => {
      const novo = new Set(prev);
      novo.delete(m.macro_catalogo_id);
      return novo;
    });
    setHorarios((h) => ({ ...h, [m.macro_catalogo_id]: isoParaDatetimeLocal(m.previsto_para) }));
  }

  function toggleMacro(id: string) {
    setMarcadas((prev) => {
      const novo = new Set(prev);
      if (novo.has(id)) {
        novo.delete(id);
        // desmarcar a macro tambem tira o "ja enviei" dela
        setJaEnviadas((je) => {
          if (!je.has(id)) return je;
          const n = new Set(je);
          n.delete(id);
          return n;
        });
      } else {
        novo.add(id);
      }
      return novo;
    });
  }

  function toggleJaEnviada(id: string) {
    setJaEnviadas((prev) => {
      const novo = new Set(prev);
      if (novo.has(id)) {
        novo.delete(id);
      } else {
        novo.add(id);
        // "ja enviei" implica selecionada (entra no historico da call)
        setMarcadas((m) => (m.has(id) ? m : new Set(m).add(id)));
      }
      return novo;
    });
  }

  function marcarTodas() {
    if (!plano) return;
    setMarcadas(new Set(plano.macros.map((m) => m.macro_catalogo_id)));
  }

  function desmarcarTodas() {
    setMarcadas(new Set());
    setJaEnviadas(new Set());
  }

  /** Pede o plano de novo (relógio de agora) e desfaz marcações e edições. */
  function refazerPelaRegra() {
    setVersaoPlano((v) => v + 1);
  }

  function alterarHorario(macroId: string, valor: string) {
    setHorarios((prev) => ({ ...prev, [macroId]: valor }));
  }

  const totalMarcadas = marcadas.size;
  // Macros marcadas sem horario definido: bloqueia submit.
  // "Ja enviei manualmente" nao exige horario (nunca sera disparada), e a
  // automatica sem edicao tambem nao (o backend aplica a regra ao salvar).
  const marcadasSemHorario = Array.from(marcadas).filter((id) => {
    if (jaEnviadas.has(id)) return false;
    const m = plano?.macros.find((x) => x.macro_catalogo_id === id);
    if (m && usaRegra(m)) return false;
    return !(horarios[id] || "").trim();
  });

  // Nuance da redistribuicao (verificada no codigo): sem a boas-vindas (pos 1)
  // pendente, a primeira macro programada sai ~15min depois da entrada do lead.
  const boasVindasManual = (() => {
    const m = plano?.macros.find((x) => x.posicao === 1);
    return !!(m && jaEnviadas.has(m.macro_catalogo_id));
  })();

  const avisosMacros = plano?.avisos.filter((a) => !ehAvisoDeLembrete(a)) ?? [];
  // O "por que não sai agora" já vem no motivo de cada lembrete: não repete.
  const avisosLembretes = (plano?.avisos.filter(ehAvisoDeLembrete) ?? []).filter((a) => {
    const prefixo = "Lembretes no privado, ";
    if (!a.startsWith(prefixo)) return true;
    const porque = a.slice(prefixo.length);
    return !plano?.lembretes.some((l) => l.motivo.includes(porque));
  });

  // Nome preenchido sozinho a partir de um lead existente. Se o número muda e
  // deixa de bater com esse lead, o nome antigo sai do campo (senão nasceria
  // um lead novo com o nome de outra pessoa).
  const nomeVeioDoLead = useRef(false);
  function limparNomeAutomatico() {
    if (nomeVeioDoLead.current) {
      nomeVeioDoLead.current = false;
      setNome("");
      setLeadAtual(null);
    }
  }

  // Quando o numero tem >= 10 digitos, busca lead existente
  useEffect(() => {
    const d = soDigitos(numero);
    if (d.length < 10) {
      limparNomeAutomatico();
      setLeadEncontrado(null);
      return;
    }
    let cancelado = false;
    setLeadEncontrado("verificando");
    const timer = window.setTimeout(async () => {
      try {
        const lead = await api.leadPorNumero(d);
        if (cancelado) return;
        if (lead) {
          setNome(lead.nome);
          nomeVeioDoLead.current = true;
          setLeadAtual(lead);
          setLeadEncontrado("existente");
        } else {
          limparNomeAutomatico();
          setLeadAtual(null);
          setLeadEncontrado("novo");
        }
      } catch {
        if (!cancelado) setLeadEncontrado(null);
      }
    }, 400);
    return () => {
      cancelado = true;
      window.clearTimeout(timer);
    };
  }, [numero]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErro(null);

    if (carregandoPlano) {
      setErro("Ainda estou calculando os horários das mensagens. Espere um instante e toque em Criar call de novo.");
      return;
    }
    if (erroPlano) {
      setErro("Não consegui calcular os horários das mensagens, então a call não foi criada. Mude a data ou o funil pra tentar de novo.");
      return;
    }
    if (soDigitos(numero).length < 10) {
      setErro("Número de WhatsApp inválido (mínimo 10 dígitos com DDD).");
      return;
    }
    if (!nome.trim()) {
      setErro("Nome do lead é obrigatório.");
      return;
    }
    if (!closer) {
      setErro("Selecione (ou crie) o closer que vai entrar no grupo junto com o lead.");
      return;
    }
    if (closer.numero_whatsapp === soDigitos(numero)) {
      setErro("O closer e o lead não podem ter o mesmo número de WhatsApp.");
      return;
    }
    if (!contexto.trim()) {
      setErro("Conta um pouco sobre o que vão conversar no contexto.");
      return;
    }
    if (exigeTextoLivre && !funilTextoLivre.trim()) {
      setErro(`Funil "${funil === "mkt" ? "MKT" : "Outro"}" exige preencher a origem.`);
      return;
    }
    const linkNormalizado = normalizarLink(linkCall);
    if (linkNormalizado && !linkValido(linkNormalizado)) {
      setErro(LINK_INVALIDO);
      return;
    }
    if (funilExigeLink && !linkCall.trim()) {
      setErro("Este funil tem macros que usam {link_call}: cole o link do Meet/Zoom.");
      return;
    }
    if (modoGrupo === "existente" && !grupoEscolhido) {
      setErro("Escolha o grupo na lista (ou cole o link de convite) na seção Grupo do WhatsApp.");
      return;
    }
    if (
      modoGrupo === "existente" &&
      grupoEscolhido?.tipo === "link" &&
      !grupoEscolhido.link.trim()
    ) {
      setErro("Cole o link de convite do grupo (chat.whatsapp.com/...).");
      return;
    }
    if (marcadasSemHorario.length > 0) {
      setErro(
        `${marcadasSemHorario.length} macro(s) marcada(s) sem horário definido. Preencha o horário de cada uma ou desmarque.`,
      );
      return;
    }

    setEnviando(true);
    try {
      // Upload da foto custom ANTES do POST da call (precisamos do path).
      // No modo "grupo existente" nao faz upload: o grupo ja tem nome e foto proprios.
      let fotoPath: string | null = null;
      if (fotoFile && modoGrupo === "nous") {
        try {
          const up = await api.uploadFotoGrupo(fotoFile);
          fotoPath = up.path;
        } catch (uperr) {
          setEnviando(false);
          setErro(`Foto do grupo: ${(uperr as Error).message}`);
          return;
        }
      }

      const isoLocal = new Date(dataHora);
      const call = await api.criarCall({
        lead: {
          nome: nome.trim(),
          numero_whatsapp: soDigitos(numero),
        },
        closer_id: closer.id,
        data_hora: isoLocal.toISOString(),
        funil,
        funil_texto_livre: exigeTextoLivre ? funilTextoLivre.trim() : null,
        contexto: contexto.trim(),
        link_call: normalizarLink(linkCall) || null,
        observacao: observacao.trim() || null,
        nome_grupo: modoGrupo === "nous" ? (nomeGrupo.trim() || null) : null,
        foto_grupo_path: fotoPath,
        grupo_existente_link:
          modoGrupo === "existente" && grupoEscolhido?.tipo === "link"
            ? grupoEscolhido.link.trim()
            : null,
        grupo_existente_jid:
          modoGrupo === "existente" && grupoEscolhido?.tipo === "jid"
            ? grupoEscolhido.group_jid
            : null,
        grupo_existente_nome:
          modoGrupo === "existente" && grupoEscolhido?.tipo === "jid"
            ? grupoEscolhido.nome
            : null,
        lembrete_vespera_texto: textosLembrete.vespera?.trim() || null,
        lembrete_dia_texto: textosLembrete.dia?.trim() || null,
        macros_selecionadas: Array.from(marcadas).map((id) => {
          const m = plano?.macros.find((x) => x.macro_catalogo_id === id);
          const manual = jaEnviadas.has(id);
          // Automatica sem edicao vai SEM horario: o backend aplica a MESMA
          // regra no instante de salvar (fonte unica). Se nesse meio tempo a
          // regra deixar a macro de fora, ela fica sem horario e a geracao a
          // pula com o motivo da regra (como a API sempre fez).
          const pelaRegra = !!m && usaRegra(m);
          return {
            macro_catalogo_id: id,
            previsto_para:
              !manual && !pelaRegra && horarios[id] ? new Date(horarios[id]).toISOString() : null,
            ja_enviada_manual: manual,
            texto_personalizado:
              !manual && textosProprios[id] !== undefined && textosProprios[id].trim() !== (modelos[id] ?? "").trim()
                ? textosProprios[id].trim() || null
                : null,
          };
        }),
      });
      navigate(`/calls/${call.id}`);
    } catch (e) {
      if (e instanceof ApiError) {
        setErro(e.message);
      } else {
        setErro((e as Error).message);
      }
    } finally {
      setEnviando(false);
    }
  }

  const funilLabel = rotuloFunil(funil);

  return (
    <>
      <header className="mb-8">
        <div className="label">
          <Link to="/calls" className="ghost-link">
            Calls
          </Link>{" "}
          / Nova
        </div>
        <h1 className="page-title mt-2">
          Nova call
        </h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-2)" }}>
          Cadastra a reunião e o lead. Quando o Nous estiver ligado ao WhatsApp,
          o grupo é criado e as macros começam a disparar sozinhas.
        </p>
      </header>

      <form onSubmit={handleSubmit} className="max-w-2xl space-y-6">
        {chipCaido && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-lg border p-4"
            style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)" }}
          >
            <ShieldAlert size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" style={{ color: "var(--danger-soft)" }} aria-hidden />
            <div className="text-sm" style={{ color: "var(--danger-soft)" }}>
              <div className="font-medium">
                Chip do WhatsApp desconectado{minChipFora !== null ? ` há ${minChipFora}min` : ""}.
              </div>
              <p className="mt-1">
                A criação do grupo e o convite vão falhar enquanto o chip estiver fora.
                Você pode salvar a call mesmo assim e criar o grupo depois, pela página da call.
              </p>
            </div>
          </div>
        )}

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="01" nome="Lead" />
          <div className="space-y-4">
            <div>
              <label className="label" htmlFor="nc-numero">Número de WhatsApp</label>
              <input
                id="nc-numero"
                className="input mt-1 font-mono"
                placeholder="+55 (11) 99999-9999"
                value={formatarNumeroDisplay(numero)}
                onChange={(e) => setNumero(soDigitos(e.target.value).slice(0, MAX_DIGITOS))}
                autoComplete="off"
                inputMode="tel"
                required
              />
              <div className="mt-1 text-xs">
                {leadEncontrado === "verificando" && (
                  <span className="inline-flex items-center gap-1.5" style={{ color: "var(--text-3)" }}>
                    <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />
                    verificando...
                  </span>
                )}
                {leadEncontrado === "existente" && (
                  <span className="inline-flex items-center gap-1.5" style={{ color: "var(--ok-soft)" }}>
                    <Check size={14} strokeWidth={1.75} aria-hidden />
                    lead encontrado: nome preenchido automaticamente
                  </span>
                )}
                {leadEncontrado === "novo" && (
                  <span className="inline-flex items-center gap-1.5" style={{ color: "var(--text-2)" }}>
                    <UserPlus size={14} strokeWidth={1.75} aria-hidden />
                    novo lead, será criado junto com a call
                  </span>
                )}
                {leadEncontrado === null && (
                  <span style={{ color: "var(--text-3)" }}>digite com DDD (ex: 11 99999-9999)</span>
                )}
              </div>
            </div>

            <div>
              <label className="label" htmlFor="nc-nome">Nome do lead</label>
              <input
                id="nc-nome"
                className="input mt-1"
                placeholder="ex: João Silva"
                value={nome}
                onChange={(e) => setNome(e.target.value)}
                maxLength={120}
                required
                disabled={leadEncontrado === "existente"}
              />
              {leadEncontrado === "existente" && (
                <div className="mt-1 flex items-center justify-between gap-3 text-xs" style={{ color: "var(--text-3)" }}>
                  <span>Lead já cadastrado. Nome ou número errado? Corrija aqui.</span>
                  <button
                    type="button"
                    className="btn-ghost shrink-0 px-2 py-1 text-xs"
                    onClick={() => setEditandoLead(true)}
                    disabled={!leadAtual}
                  >
                    <Pencil size={14} strokeWidth={1.75} aria-hidden />
                    editar lead
                  </button>
                </div>
              )}
              <EditarLeadModal
                open={editandoLead}
                onClose={() => setEditandoLead(false)}
                lead={leadAtual}
                onSalvo={(l) => {
                  setLeadAtual(l);
                  setNome(l.nome);
                  setNumero(soDigitos(l.numero_whatsapp).slice(0, MAX_DIGITOS));
                }}
              />
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="02" nome="Call" />
          <div className="space-y-4">
            <div>
              <label className="label">Closer da call</label>
              <CloserPicker selecionado={closer} onSelecionar={setCloser} />
              <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                Quem entra no grupo junto com o lead pra conduzir. Selecione um closer
                existente ou crie um novo aqui mesmo.
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div>
                <label className="label" htmlFor="nc-datahora">Data e hora</label>
                <input
                  id="nc-datahora"
                  type="datetime-local"
                  className="input mt-1 font-mono"
                  value={dataHora}
                  onChange={(e) => setDataHora(e.target.value)}
                  required
                />
              </div>

              <div>
                <label className="label" htmlFor="nc-link">
                  Link da call (Meet/Zoom)
                  {funilExigeLink && <span className="ml-2" style={{ color: "var(--ink-3)" }}>obrigatório</span>}
                </label>
                <input
                  id="nc-link"
                  className="input mt-1"
                  placeholder="meet.google.com/abc-defg-hij"
                  value={linkCall}
                  onChange={(e) => setLinkCall(e.target.value)}
                  onBlur={() => setLinkCall((v) => normalizarLink(v))}
                  type="text"
                  inputMode="url"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  required={funilExigeLink}
                />
              </div>

              <div className="lg:col-span-2 text-xs">
                {exigeLinkIndeterminado ? (
                  <span className="inline-flex items-start gap-1.5" style={{ color: "var(--warn-soft)" }}>
                    <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                    <span>
                      Não deu pra confirmar com o servidor se este funil exige link.
                      Por segurança, o link está sendo tratado como obrigatório.
                    </span>
                  </span>
                ) : funilExigeLink ? (
                  <span className="inline-flex items-start gap-1.5" style={{ color: "var(--ink-3)" }}>
                    <Link2 size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                    <span>
                      Macros ativas deste funil usam <code className="font-mono">{`{link_call}`}</code>:
                      sem link cadastrado o disparo é bloqueado.
                    </span>
                  </span>
                ) : (
                  <span style={{ color: "var(--text-3)" }}>
                    Nenhuma macro ativa deste funil usa o link. Pode deixar vazio.
                  </span>
                )}
              </div>
            </div>

            <div>
              <label className="label" htmlFor="nc-contexto">Contexto da call</label>
              <textarea
                id="nc-contexto"
                className="input mt-1 min-h-24 resize-y"
                placeholder="Sobre o que vão conversar, o que o lead pediu, o que ele precisa saber..."
                value={contexto}
                onChange={(e) => setContexto(e.target.value)}
                required
              />
              <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                Esse texto entra em macros que usam <code className="font-mono">{`{contexto}`}</code>.
              </div>
            </div>

            <div>
              <label className="label" htmlFor="nc-obs">Observação (opcional)</label>
              <input
                id="nc-obs"
                className="input mt-1"
                placeholder="ex: Indicado pelo Pedro, prefere áudio"
                value={observacao}
                onChange={(e) => setObservacao(e.target.value)}
              />
              {leadEncontrado !== "existente" && (
                <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>Fica salvo na ficha do lead.</div>
              )}
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="03" nome="Funil e macros" />
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div>
                <label className="label" htmlFor="nc-funil">Funil</label>
                <select
                  id="nc-funil"
                  className="input mt-1"
                  value={funil}
                  onChange={(e) => setFunil(e.target.value as Funil)}
                >
                  {funis.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </div>

              {exigeTextoLivre && (
                <div>
                  <label className="label" htmlFor="nc-origem">
                    Origem ({funil === "mkt" ? "campanha" : "descreva"})
                  </label>
                  <input
                    id="nc-origem"
                    className="input mt-1"
                    placeholder={
                      funil === "mkt"
                        ? "ex: Anúncio Instagram - novembro"
                        : "ex: parceria com X"
                    }
                    value={funilTextoLivre}
                    onChange={(e) => setFunilTextoLivre(e.target.value)}
                    maxLength={200}
                    required
                  />
                </div>
              )}
            </div>

            <div className="flex items-baseline justify-between gap-4">
              <div className="text-xs" style={{ color: "var(--text-3)" }}>
                As macros 1 a 6 seguem a regra pela distância até a call. Desmarque o que
                não quer disparar. O horário das macros 2, 3 e 4 dá pra editar.
              </div>
              {plano && plano.macros.length > 0 && (
                <div className="shrink-0 text-xs" style={{ color: "var(--text-3)" }}>
                  <span className="num font-mono font-medium" style={{ color: "var(--text-1)" }}>{totalMarcadas}</span> de{" "}
                  <span className="font-mono">{plano.macros.length}</span> marcadas
                </div>
              )}
            </div>

            {carregandoPlano && (
              <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
                <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                Calculando o plano...
              </div>
            )}

            {erroPlano && (
              <div
                className="flex items-start gap-2 rounded-lg border p-3 text-sm"
                style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)", color: "var(--danger-soft)" }}
              >
                <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                <span>Não deu pra calcular o plano das macros ({erroPlano})</span>
              </div>
            )}

            {!carregandoPlano && plano && plano.macros.length === 0 && (
              <div
                className="rounded-lg border p-3 text-sm"
                style={{ borderColor: "var(--border-1)", background: "var(--glass-2)", color: "var(--text-2)" }}
              >
                Nenhuma macro ativa no funil <strong style={{ color: "var(--text-1)" }}>{funilLabel}</strong>.
                Cadastre em{" "}
                <Link to="/macros" className="hover:underline" style={{ color: "var(--ink-3)" }}>
                  Macros
                </Link>{" "}
                antes.
              </div>
            )}

            {!carregandoPlano && plano && plano.macros.length > 0 && (
              <>
                {avisosMacros.length > 0 && (
                  <div
                    className="flex items-start gap-2 rounded-lg border p-3 text-sm"
                    style={{ borderColor: "var(--border-1)", background: "var(--glass-2)", color: "var(--text-2)" }}
                  >
                    <Info size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" style={{ color: "var(--text-2)" }} aria-hidden />
                    <div className="space-y-1">
                      {avisosMacros.map((a) => (
                        <p key={a}>{a}.</p>
                      ))}
                      <p>Os horários automáticos são conferidos de novo na hora de salvar, pela mesma regra.</p>
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap gap-2">
                  <button type="button" onClick={refazerPelaRegra} className="btn-ghost px-2 py-1 text-xs">
                    <RotateCcw size={14} strokeWidth={1.75} aria-hidden />
                    refazer pela regra
                  </button>
                  <button type="button" onClick={marcarTodas} className="btn-ghost px-2 py-1 text-xs">
                    marcar todas
                  </button>
                  <button type="button" onClick={desmarcarTodas} className="btn-ghost px-2 py-1 text-xs">
                    desmarcar todas
                  </button>
                </div>

                {modoGrupo === "existente" && boasVindasManual && (
                  <div
                    className="flex items-start gap-2 rounded-lg border p-3 text-xs"
                    style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", color: "var(--warn-soft)" }}
                  >
                    <Info size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                    <span>
                      Sem a boas-vindas pendente, a primeira macro programada sai
                      cerca de 15min depois do lead entrar no grupo (não na hora exata da entrada).
                    </span>
                  </div>
                )}

                <div className="space-y-2">
                  {plano.macros.map((m: MacroPlano) => {
                    const id = m.macro_catalogo_id;
                    const marcada = marcadas.has(id);
                    const jaEnviei = jaEnviadas.has(id);
                    const automatica = ehAutomatica(m);
                    const editada = automatica && editadas.has(id);
                    const naRegra = POSICOES_AUTO.has(m.posicao);
                    const semHorario = marcada && !jaEnviei && !usaRegra(m) && !(horarios[id] || "").trim();
                    const fase = fases[id];
                    const campoHorario = (
                      <div className="flex flex-wrap items-center gap-2">
                        <label className="whitespace-nowrap text-xs" style={{ color: "var(--text-3)" }} htmlFor={`nc-hora-${id}`}>
                          Disparar em
                        </label>
                        <input
                          id={`nc-hora-${id}`}
                          type="datetime-local"
                          value={horarios[id] ?? ""}
                          onChange={(e) => alterarHorario(id, e.target.value)}
                          disabled={!marcada}
                          className="input w-44 py-1 font-mono text-xs"
                          style={semHorario ? { borderColor: "var(--danger)" } : undefined}
                        />
                        {semHorario && <span className="text-xs" style={{ color: "var(--danger-soft)" }}>obrigatório</span>}
                      </div>
                    );
                    return (
                      <div
                        key={id}
                        className="rounded-lg border p-3 transition duration-150"
                        style={
                          semHorario
                            ? { borderColor: "var(--danger)", background: "var(--glass-2)" }
                            : marcada
                              ? { borderColor: "var(--border-2)", background: "var(--glass-2)" }
                              : { borderColor: "var(--border-1)", background: "var(--bg-1)" }
                        }
                      >
                        <label className="flex cursor-pointer items-start gap-3">
                          <input
                            type="checkbox"
                            checked={marcada}
                            onChange={() => toggleMacro(id)}
                            className="mt-0.5 h-4 w-4 cursor-pointer"
                            style={{ accentColor: "var(--ink)" }}
                          />
                          <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-2">
                            <span className="font-mono text-xs" style={{ color: "var(--text-3)" }}>#{m.posicao}</span>
                            <span
                              className={`text-sm ${marcada ? "font-medium" : ""}`}
                              style={{ color: marcada ? "var(--text-1)" : "var(--text-2)" }}
                            >
                              {m.nome}
                            </span>
                            {fase && <span className="funil-tag">{FASE_LABEL[fase] ?? fase}</span>}
                          </span>
                        </label>
                        <div className="mt-2 space-y-2 pl-7">
                          {modoGrupo === "existente" && marcada && (
                            <div>
                              <label className="flex cursor-pointer items-center gap-2 text-xs" style={{ color: "var(--text-2)" }}>
                                <input
                                  type="checkbox"
                                  checked={jaEnviei}
                                  onChange={() => toggleJaEnviada(id)}
                                  className="h-3.5 w-3.5 cursor-pointer"
                                  style={{ accentColor: "var(--ink)" }}
                                />
                                já enviei essa manualmente
                              </label>
                              {jaEnviei && (
                                <span className="badge mt-1.5" style={{ background: "var(--glass-2)", color: "var(--text-2)" }}>
                                  <Check size={13} strokeWidth={1.75} style={{ color: "var(--ok-soft)" }} aria-hidden />
                                  não será reenviada, entra só no histórico
                                </span>
                              )}
                            </div>
                          )}
                          {jaEnviei ? null : automatica && !editada ? (
                            <>
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="badge" style={{ background: "var(--glass-2)", color: "var(--text-2)" }}>
                                  <Zap size={14} strokeWidth={1.75} style={{ color: "var(--ink-3)" }} aria-hidden />
                                  automático
                                  {m.posicao !== 1 && m.previsto_para ? ` · ${formatarDiaHora(m.previsto_para)}` : ""}
                                </span>
                                {POSICOES_EDITAVEIS.has(m.posicao) && marcada && (
                                  <button type="button" onClick={() => editarHorario(m)} className="btn-ghost px-2 py-1 text-xs">
                                    <Pencil size={13} strokeWidth={1.75} aria-hidden />
                                    editar
                                  </button>
                                )}
                              </div>
                              <div className="text-xs" style={{ color: "var(--text-3)" }}>
                                {m.motivo}
                                {m.depende_da_entrada && m.posicao !== 1
                                  ? ". Estimativa se o lead entrar agora, recalculada quando ele entrar"
                                  : ""}
                              </div>
                            </>
                          ) : editada ? (
                            <>
                              <div className="flex flex-wrap items-center gap-2">
                                {campoHorario}
                                <button type="button" onClick={() => voltarAoAutomatico(m)} className="btn-ghost px-2 py-1 text-xs">
                                  <RotateCcw size={13} strokeWidth={1.75} aria-hidden />
                                  voltar pro automático
                                </button>
                              </div>
                              <div className="text-xs" style={{ color: "var(--text-3)" }}>
                                Pela regra seria {formatarDiaHora(m.previsto_para)} ({m.motivo})
                              </div>
                            </>
                          ) : naRegra ? (
                            <>
                              <div className="text-xs" style={{ color: "var(--text-3)" }}>
                                A regra deixou de fora, {m.motivo}.
                                {marcada ? " Marcou mesmo assim, então escolha o horário." : ""}
                              </div>
                              {marcada && campoHorario}
                            </>
                          ) : (
                            <>
                              {campoHorario}
                              <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                                sugestão{" "}
                                <span className="num font-mono">
                                  {formatarHorarioPrevisto(m.previsto_para)}
                                </span>{" "}
                                ({m.motivo})
                              </div>
                            </>
                          )}
                          {marcada && !jaEnviei && modelos[id] !== undefined && (
                            textosProprios[id] === undefined ? (
                              <button
                                type="button"
                                className="btn-ghost px-2 py-1 text-xs"
                                onClick={() => setTextosProprios((t) => ({ ...t, [id]: modelos[id] }))}
                              >
                                <Pencil size={13} strokeWidth={1.75} aria-hidden />
                                editar o texto só pra esta call
                              </button>
                            ) : (
                              <div className="space-y-2">
                                <label className="label" htmlFor={`nc-texto-${id}`}>
                                  Texto desta mensagem nesta call
                                </label>
                                <textarea
                                  id={`nc-texto-${id}`}
                                  className="input min-h-[180px] whitespace-pre-wrap"
                                  value={textosProprios[id]}
                                  onChange={(e) => setTextosProprios((t) => ({ ...t, [id]: e.target.value }))}
                                />
                                <div className="text-xs" style={{ color: "var(--text-3)" }}>
                                  Já vem com o modelo pronto do funil. O que você mudar aqui vale só pra esta call.
                                  Os campos entre chaves são preenchidos sozinhos: {"{nome_lead}"}, {"{data_call}"},
                                  {"{hora_call}"}, {"{link_call}"}, {"{contexto}"} e {"{funil}"}.
                                </div>
                                <div className="flex flex-wrap gap-2">
                                  <button
                                    type="button"
                                    className="btn-ghost px-2 py-1 text-xs"
                                    onClick={() => setTextosProprios((t) => ({ ...t, [id]: modelos[id] }))}
                                  >
                                    <RotateCcw size={13} strokeWidth={1.75} aria-hidden />
                                    voltar pro modelo pronto
                                  </button>
                                  <button
                                    type="button"
                                    className="btn-ghost px-2 py-1 text-xs"
                                    onClick={() =>
                                      setTextosProprios((t) => {
                                        const { [id]: _fora, ...resto } = t;
                                        return resto;
                                      })
                                    }
                                  >
                                    fechar e usar o modelo
                                  </button>
                                </div>
                              </div>
                            )
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="04" nome="Lembretes no privado" />
          <div className="space-y-3">
            <p className="text-xs" style={{ color: "var(--text-3)" }}>
              Mensagem no privado do lead (nunca no grupo), pelo chip do Nous, avisando que o
              nosso especialista já está com tudo pronto. Nascem junto com a call.
            </p>

            {carregandoPlano && (
              <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
                <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                Calculando os lembretes...
              </div>
            )}

            {!carregandoPlano && !plano && (
              <div className="text-sm" style={{ color: "var(--text-3)" }}>
                Os lembretes aparecem aqui assim que a data e o funil estiverem preenchidos.
              </div>
            )}

            {!carregandoPlano && plano && (
              <ul className="space-y-2">
                {plano.lembretes.map((l) => (
                  <li
                    key={l.tipo}
                    className="rounded-lg border p-3"
                    style={
                      l.vai_enviar
                        ? { borderColor: "var(--border-2)", background: "var(--glass-2)" }
                        : { borderColor: "var(--border-1)", background: "var(--bg-1)" }
                    }
                  >
                    <div className="flex flex-wrap items-baseline gap-2">
                      <MessageCircle size={14} strokeWidth={1.75} className="self-center" style={{ color: "var(--text-3)" }} aria-hidden />
                      <span className="text-sm font-medium" style={{ color: "var(--text-1)" }}>
                        {TIPO_LEMBRETE_LABEL[l.tipo]}
                      </span>
                      {l.previsto_para && (
                        <span className="num font-mono text-xs" style={{ color: "var(--text-2)" }}>
                          {formatarDiaHora(l.previsto_para)}
                        </span>
                      )}
                      <span className={`chip ${l.vai_enviar ? "chip-violet" : "chip-mut"}`}>
                        <i className="chip-dot" aria-hidden />
                        {l.vai_enviar ? "vai sair" : l.previsto_para ? "não sai agora" : "não sai"}
                      </span>
                    </div>
                    <div className="mt-1 pl-[22px] text-xs" style={{ color: "var(--text-3)" }}>{l.motivo}</div>
                    {l.previsto_para && l.modelo && (
                      <div className="mt-2 pl-[22px]">
                        {textosLembrete[l.tipo] === undefined ? (
                          <button
                            type="button"
                            className="btn-ghost px-2 py-1 text-xs"
                            onClick={() => setTextosLembrete((t) => ({ ...t, [l.tipo]: l.modelo ?? "" }))}
                          >
                            <Pencil size={13} strokeWidth={1.75} aria-hidden />
                            editar o texto só pra esta call
                          </button>
                        ) : (
                          <div className="space-y-2">
                            <label className="label" htmlFor={`nc-lembrete-${l.tipo}`}>
                              Texto deste lembrete nesta call
                            </label>
                            <textarea
                              id={`nc-lembrete-${l.tipo}`}
                              className="input min-h-[130px] whitespace-pre-wrap"
                              value={textosLembrete[l.tipo]}
                              onChange={(e) => setTextosLembrete((t) => ({ ...t, [l.tipo]: e.target.value }))}
                            />
                            <div className="text-xs" style={{ color: "var(--text-3)" }}>
                              Já vem com o texto padrão. O que você mudar aqui vale só pra esta call. Os campos{" "}
                              {"{nome}"} e {"{hora}"} são preenchidos sozinhos.
                            </div>
                            <div className="flex flex-wrap gap-2">
                              <button
                                type="button"
                                className="btn-ghost px-2 py-1 text-xs"
                                onClick={() => setTextosLembrete((t) => ({ ...t, [l.tipo]: l.modelo ?? "" }))}
                              >
                                <RotateCcw size={13} strokeWidth={1.75} aria-hidden />
                                voltar pro texto padrão
                              </button>
                              <button
                                type="button"
                                className="btn-ghost px-2 py-1 text-xs"
                                onClick={() =>
                                  setTextosLembrete((t) => {
                                    const { [l.tipo]: _fora, ...resto } = t;
                                    return resto;
                                  })
                                }
                              >
                                fechar e usar o padrão
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {!carregandoPlano && avisosLembretes.length > 0 && (
              <div className="space-y-1 text-xs" style={{ color: "var(--text-3)" }}>
                {avisosLembretes.map((a) => (
                  <p key={a} className="flex items-start gap-1.5">
                    <Info size={13} strokeWidth={1.75} className="mt-px shrink-0" aria-hidden />
                    <span>{a}.</span>
                  </p>
                ))}
              </div>
            )}
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="05" nome="Grupo do WhatsApp" />
          <div className="space-y-4">
            <div className="text-xs" style={{ color: "var(--text-3)" }}>
              O Nous cria o grupo automaticamente, ou você usa um grupo que já criou na mão.
            </div>

            {/* Chave: Nous cria x grupo ja existente */}
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => {
                  setModoGrupo("nous");
                  setGrupoEscolhido(null);
                  setJaEnviadas(new Set());
                }}
                aria-pressed={modoGrupo === "nous"}
                className={`rounded-lg border px-3 py-2 text-left text-sm transition duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--ink)] ${
                  modoGrupo === "nous"
                    ? "border-[color:var(--ink)] bg-[color:var(--glass-2)] text-[color:var(--text-1)]"
                    : "border-[color:var(--border-1)] text-[color:var(--text-2)] hover:border-[color:var(--border-2)]"
                }`}
              >
                <div className="font-medium">O Nous cria o grupo</div>
                <div className="mt-0.5 text-xs" style={{ color: "var(--text-3)" }}>Fluxo automático de sempre.</div>
              </button>
              <button
                type="button"
                onClick={() => setModoGrupo("existente")}
                aria-pressed={modoGrupo === "existente"}
                className={`rounded-lg border px-3 py-2 text-left text-sm transition duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--ink)] ${
                  modoGrupo === "existente"
                    ? "border-[color:var(--ink)] bg-[color:var(--glass-2)] text-[color:var(--text-1)]"
                    : "border-[color:var(--border-1)] text-[color:var(--text-2)] hover:border-[color:var(--border-2)]"
                }`}
              >
                <div className="font-medium">Já tenho o grupo</div>
                <div className="mt-0.5 text-xs" style={{ color: "var(--text-3)" }}>Escolher na lista dos grupos do chip (ou colar o link).</div>
              </button>
            </div>

            {modoGrupo === "nous" ? (
              <>
                <div>
                  <label className="label" htmlFor="nc-nomegrupo">Nome do grupo</label>
                  <input
                    id="nc-nomegrupo"
                    className="input mt-1"
                    placeholder="🔵 {nome_lead} - Consultoria"
                    value={nomeGrupo}
                    onChange={(e) => setNomeGrupo(e.target.value)}
                    maxLength={200}
                  />
                  {nome.trim() && (
                    <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                      Pré-visualização:{" "}
                      <span style={{ color: "var(--text-2)" }}>
                        {nomeGrupo.trim().replace("{nome_lead}", nome.trim()) || "(usará o padrão do sistema)"}
                      </span>
                    </div>
                  )}
                </div>

                <div>
                  <label className="label" htmlFor="nc-foto">
                    Foto do grupo (opcional)
                    <span className="ml-2 text-xs normal-case tracking-normal" style={{ color: "var(--text-3)" }}>
                      PNG, JPG ou WEBP, até 3 MB
                    </span>
                  </label>
                  <input
                    id="nc-foto"
                    type="file"
                    accept="image/png,image/jpeg,image/jpg,image/webp"
                    onChange={(e) => {
                      const f = e.target.files?.[0] ?? null;
                      setFotoFile(f);
                      if (fotoPreview) URL.revokeObjectURL(fotoPreview);
                      setFotoPreview(f ? URL.createObjectURL(f) : null);
                    }}
                    className="mt-1 block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-[color:var(--bg-2)] file:px-3 file:py-1.5 file:text-xs file:text-[color:var(--text-1)] file:transition file:duration-150 hover:file:bg-[color:var(--border-1)]"
                    style={{ color: "var(--text-2)" }}
                  />
                  {fotoPreview ? (
                    <div className="mt-2 flex items-center gap-3">
                      <img
                        src={fotoPreview}
                        alt="prévia da foto do grupo"
                        className="h-16 w-16 rounded-md border object-cover"
                        style={{ borderColor: "var(--border-1)" }}
                      />
                      <button
                        type="button"
                        onClick={() => {
                          setFotoFile(null);
                          if (fotoPreview) URL.revokeObjectURL(fotoPreview);
                          setFotoPreview(null);
                        }}
                        className="btn-ghost px-2 py-1 text-xs"
                      >
                        remover
                      </button>
                    </div>
                  ) : (
                    <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                      Se deixar vazio, o sistema usa a foto padrão (configurada pelo administrador).
                    </div>
                  )}
                </div>
              </>
            ) : (
              <div>
                <GrupoPicker value={grupoEscolhido} onChange={setGrupoEscolhido} />
                <div className="mt-2 text-xs" style={{ color: "var(--text-3)" }}>
                  O Nous passa a gerenciar as macros desse grupo. O nome e a foto
                  são os do grupo que você já criou. Se o lead já estiver dentro,
                  o Nous detecta na hora.
                </div>
              </div>
            )}
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="06" nome="Resumo" />
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
            <div>
              <dt className="label">Lead</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>{nome.trim() || "sem nome ainda"}</dd>
              <dd className="font-mono text-xs" style={{ color: "var(--text-3)" }}>
                {numero ? formatarNumeroDisplay(numero) : "sem número"}
              </dd>
            </div>
            <div>
              <dt className="label">Closer</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>{closer ? closer.nome : "não selecionado"}</dd>
              {closer && (
                <dd className="font-mono text-xs" style={{ color: "var(--text-3)" }}>
                  {formatarNumeroDisplay(closer.numero_whatsapp)}
                </dd>
              )}
            </div>
            <div>
              <dt className="label">Data e hora</dt>
              <dd className="num mt-0.5 font-mono" style={{ color: "var(--text-1)" }}>
                {dataHora ? formatarHorarioPrevisto(dataHora) : "sem data"}
              </dd>
            </div>
            <div>
              <dt className="label">Funil</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>
                {funilLabel}
                {exigeTextoLivre && funilTextoLivre.trim() && (
                  <span style={{ color: "var(--text-2)" }}> · {funilTextoLivre.trim()}</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="label">Link da call</dt>
              <dd className="mt-0.5">
                {linkCall.trim() ? (
                  <span className="break-all" style={{ color: "var(--text-1)" }}>{normalizarLink(linkCall)}</span>
                ) : funilExigeLink ? (
                  <span style={{ color: "var(--danger-soft)" }}>faltando (obrigatório neste funil)</span>
                ) : (
                  <span style={{ color: "var(--text-2)" }}>sem link</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="label">Grupo</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>
                {modoGrupo === "nous"
                  ? "o Nous cria"
                  : grupoEscolhido?.tipo === "jid"
                    ? grupoEscolhido.nome
                    : grupoEscolhido?.tipo === "link"
                      ? "grupo existente (via link)"
                      : "grupo existente (não escolhido ainda)"}
              </dd>
            </div>
            <div className="col-span-2">
              <dt className="label">Macros</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>
                <span className="num font-mono">{totalMarcadas - jaEnviadas.size}</span> marcada(s) pra disparo
                {jaEnviadas.size > 0 && (
                  <span style={{ color: "var(--text-2)" }}>
                    {" "}
                    · <span className="num font-mono">{jaEnviadas.size}</span> já enviada(s) manualmente (só histórico)
                  </span>
                )}
                {marcadasSemHorario.length > 0 && (
                  <span style={{ color: "var(--danger-soft)" }}>
                    {" "}
                    · {marcadasSemHorario.length} sem horário definido
                  </span>
                )}
                {editadas.size > 0 && (
                  <span style={{ color: "var(--text-2)" }}>
                    {" "}
                    · <span className="num font-mono">{editadas.size}</span> com horário editado por você
                  </span>
                )}
              </dd>
            </div>
            <div className="col-span-2">
              <dt className="label">Lembretes no privado</dt>
              <dd className="mt-0.5" style={{ color: "var(--text-1)" }}>
                {!plano
                  ? "aguardando o plano"
                  : plano.lembretes
                      .map((l) =>
                        `${TIPO_LEMBRETE_LABEL[l.tipo].toLowerCase()} ${
                          l.vai_enviar && l.previsto_para ? formatarDiaHora(l.previsto_para) : "não sai"
                        }`,
                      )
                      .join(" · ")}
              </dd>
            </div>
          </dl>
        </section>

        {erro && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-lg border p-4 text-sm"
            style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)", color: "var(--danger-soft)" }}
          >
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <span>{erro}</span>
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Link to="/calls" className="btn-ghost">
            Cancelar
          </Link>
          <button type="submit" className="btn-primary" disabled={enviando || carregandoPlano}>
            {enviando && (
              <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
            )}
            {enviando ? "Salvando..." : "Criar call"}
          </button>
        </div>
      </form>
    </>
  );
}
