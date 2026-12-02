import { useEffect, useMemo, useState } from "react";
import type { CSSProperties } from "react";
import {
  AlertTriangle,
  Archive,
  ArchiveRestore,
  ChevronRight,
  Inbox,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  X,
} from "lucide-react";
import { Modal } from "@/components/Modal";
import { MacroForm } from "@/components/MacroForm";
import { FunilConviteForm } from "@/components/FunilConviteForm";
import { recarregarFunis, rotuloFunil, useFunis } from "@/lib/funis";
import type { FunilConfig } from "@/types/funilConfig";
import { api, ApiError } from "@/lib/api";
import {
  FASES,
  LIMITE_POR_FUNIL,
  type Funil,
  type Macro,
  type MacroPayload,
} from "@/types/macro";

export function MacrosPage() {
  const [funilAtivo, setFunilAtivo] = useState<Funil>("outbound");
  const [macros, setMacros] = useState<Macro[]>([]);
  const [carregando, setCarregando] = useState(true);
  const [erro, setErro] = useState<string | null>(null);
  const [erroAcao, setErroAcao] = useState<string | null>(null);
  const [arquivandoId, setArquivandoId] = useState<string | null>(null);
  const [reativandoId, setReativandoId] = useState<string | null>(null);
  const [mostrarArquivadas, setMostrarArquivadas] = useState(false);
  const [editando, setEditando] = useState<Macro | null>(null);
  const [criando, setCriando] = useState(false);
  const funis = useFunis();
  // Convite de cada funil (antes morava na tela de Funis).
  const [convites, setConvites] = useState<FunilConfig[]>([]);
  const [erroConvites, setErroConvites] = useState<string | null>(null);
  const [editandoConvite, setEditandoConvite] = useState(false);
  const [criandoFunil, setCriandoFunil] = useState(false);
  const convite = convites.find((c) => c.funil === funilAtivo) ?? null;

  async function carregarConvites() {
    try {
      setConvites(await api.listarFunisConfig());
      setErroConvites(null);
    } catch (e) {
      setErroConvites((e as Error).message);
    }
  }

  useEffect(() => {
    carregarConvites();
  }, []);

  async function aoCriarFunil(cfg: FunilConfig) {
    setCriandoFunil(false);
    await Promise.all([recarregarFunis(), carregarConvites()]);
    setFunilAtivo(cfg.funil);
    setCriando(true); // segue direto pra primeira macro do funil novo
  }

  async function carregar(opts?: { silencioso?: boolean }) {
    if (!opts?.silencioso) {
      setCarregando(true);
      setErro(null);
    }
    try {
      const data = await api.listarMacros({ funil: funilAtivo });
      setMacros(data);
      setErro(null);
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setCarregando(false);
    }
  }

  useEffect(() => {
    setErroAcao(null);
    carregar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [funilAtivo]);

  const ativas = useMemo(
    () => macros.filter((m) => m.ativo).sort((a, b) => a.posicao - b.posicao),
    [macros],
  );
  const arquivadas = useMemo(() => macros.filter((m) => !m.ativo), [macros]);

  const totalAtivas = ativas.length;
  const cheio = totalAtivas >= LIMITE_POR_FUNIL;

  async function handleCriar(payload: MacroPayload) {
    try {
      await api.criarMacro(payload);
      setCriando(false);
      await carregar();
    } catch (e) {
      if (e instanceof ApiError) throw new Error(e.message);
      throw e;
    }
  }

  async function handleEditar(payload: MacroPayload) {
    if (!editando) return;
    await api.editarMacro(editando.id, payload);
    setEditando(null);
    await carregar();
  }

  async function handleArquivar(macro: Macro) {
    if (!confirm(`Arquivar "${macro.titulo}"? Ela some das listas mas mantém o histórico.`)) return;
    setErroAcao(null);
    setArquivandoId(macro.id);
    try {
      await api.arquivarMacro(macro.id);
    } catch (e) {
      setErroAcao(`Falha ao arquivar "${macro.titulo}": ${(e as Error).message}`);
    } finally {
      setArquivandoId(null);
      // Recarrega SEMPRE (sucesso ou falha): a tela reflete o estado real do servidor,
      // nunca finge que a macro foi arquivada.
      await carregar({ silencioso: true });
    }
  }

  async function handleReativar(macro: Macro) {
    setErroAcao(null);
    setReativandoId(macro.id);
    try {
      await api.reativarMacro(macro.id);
    } catch (e) {
      setErroAcao(`Falha ao reativar "${macro.titulo}": ${(e as Error).message}`);
    } finally {
      setReativandoId(null);
      await carregar({ silencioso: true });
    }
  }

  return (
    <>
      <header className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="page-title">Macros</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-2)" }}>
            Cada funil tem a mensagem de convite e as macros que o Nous dispara nas calls. Até{" "}
            {LIMITE_POR_FUNIL} macros ativas por funil.
          </p>
        </div>
        <button onClick={() => setCriandoFunil(true)} className="btn-primary shrink-0">
          <Plus size={16} strokeWidth={1.75} aria-hidden />
          Criar Funil e Macro
        </button>
      </header>

      <section className="mb-8">
        <div className="flex items-center justify-between gap-4">
          <div className="label-tech">01 · Funil</div>
          <div
            className="label num"
            style={cheio ? { color: "var(--warn-soft)" } : undefined}
            title={cheio ? "Limite de macros ativas atingido neste funil" : undefined}
          >
            {totalAtivas}/{LIMITE_POR_FUNIL} ativas
          </div>
        </div>
        <div className="hr-glow mb-4 mt-1.5" />
        <div
          className="no-scrollbar flex max-w-full items-center gap-1 overflow-x-auto pb-1"
          role="tablist"
          aria-label="Funil"
        >
          {funis.map((f) => {
            const ativo = funilAtivo === f.value;
            return (
              <button
                key={f.value}
                role="tab"
                aria-selected={ativo}
                onClick={() => setFunilAtivo(f.value)}
                className={`nav-pill shrink-0 active:translate-y-px ${
                  ativo ? "nav-pill-active" : ""
                }`}
              >
                {f.label}
              </button>
            );
          })}
        </div>
      </section>

      <section className="mb-8">
        <div className="label-tech">02 · Mensagem de convite · {rotuloFunil(funilAtivo)}</div>
        <div className="hr-glow mb-4 mt-1.5" />
        {erroConvites ? (
          <div
            className="flex items-start gap-3 border p-4 text-sm"
            style={{
              borderRadius: "var(--r-card-sm)",
              background: "var(--danger-bg)",
              borderColor: "var(--danger-line)",
              color: "var(--danger-soft)",
            }}
          >
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <div className="min-w-0 flex-1">
              <div>Não deu pra carregar a mensagem de convite: {erroConvites}</div>
              <button onClick={carregarConvites} className="btn-danger mt-3 text-xs">
                <RefreshCw size={16} strokeWidth={1.75} aria-hidden />
                Tentar de novo
              </button>
            </div>
          </div>
        ) : convite ? (
          <div className="card flex flex-wrap items-start gap-4 p-5 sm:flex-nowrap">
            <div className="min-w-0 flex-1 basis-48">
              {convite.configurado ? (
                <div
                  className="line-clamp-3 whitespace-pre-wrap text-sm"
                  style={{ color: "var(--text-2)" }}
                >
                  {convite.mensagem_convite_template}
                </div>
              ) : (
                <div className="text-sm" style={{ color: "var(--warn-soft)" }}>
                  Este funil ainda não tem mensagem de convite. Sem ela não dá pra cadastrar call
                  nele.
                </div>
              )}
              <div className="mt-2 text-xs" style={{ color: "var(--text-3)" }}>
                Vai no privado do lead quando o Nous não consegue colocar ele direto no grupo.
              </div>
            </div>
            <button
              onClick={() => setEditandoConvite(true)}
              className="btn-ghost ml-auto shrink-0 text-xs"
            >
              <Pencil size={16} strokeWidth={1.75} aria-hidden />
              {convite.configurado ? "Editar" : "Configurar"}
            </button>
          </div>
        ) : null}
      </section>

      <section>
        <div className="flex items-center justify-between gap-4">
          <div className="label-tech">03 · Macros ativas</div>
          <button
            onClick={() => setCriando(true)}
            className="btn-ghost shrink-0 text-xs"
            disabled={cheio}
            title={cheio ? "Funil cheio: arquive uma macro antes de criar outra" : undefined}
          >
            <Plus size={16} strokeWidth={1.75} aria-hidden />
            Nova macro neste funil
          </button>
        </div>
        <div className="hr-glow mb-4 mt-1.5" />

        {erroAcao && (
          <div
            className="mb-4 flex items-start gap-3 border p-4 text-sm"
            style={{
              borderRadius: "var(--r-card-sm)",
              background: "var(--danger-bg)",
              borderColor: "var(--danger-line)",
              color: "var(--danger-soft)",
            }}
            role="alert"
          >
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <div className="min-w-0 flex-1">{erroAcao}</div>
            <button
              onClick={() => setErroAcao(null)}
              className="shrink-0 rounded-md p-1.5 transition duration-150 hover:bg-danger/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger/60"
              aria-label="Dispensar aviso"
            >
              <X size={14} strokeWidth={1.75} aria-hidden />
            </button>
          </div>
        )}

        {carregando ? (
          <div
            className="flex items-center justify-center gap-2 py-12 text-sm"
            style={{ color: "var(--text-2)" }}
          >
            <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
            Carregando macros...
          </div>
        ) : erro ? (
          <div
            className="flex items-start gap-3 border p-4 text-sm"
            style={{
              borderRadius: "var(--r-card-sm)",
              background: "var(--danger-bg)",
              borderColor: "var(--danger-line)",
              color: "var(--danger-soft)",
            }}
          >
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <div className="min-w-0 flex-1">
              <div>Não deu pra carregar as macros deste funil: {erro}</div>
              <button onClick={() => carregar()} className="btn-danger mt-3 text-xs">
                <RefreshCw size={16} strokeWidth={1.75} aria-hidden />
                Tentar de novo
              </button>
            </div>
          </div>
        ) : ativas.length === 0 ? (
          <div className="card flex flex-col items-center gap-3 px-6 py-16 text-center">
            <Inbox size={24} strokeWidth={1.75} style={{ color: "var(--text-3)" }} aria-hidden />
            <div className="text-base" style={{ color: "var(--text-1)" }}>
              Nenhuma macro neste funil ainda
            </div>
            <div className="text-sm" style={{ color: "var(--text-3)" }}>
              Crie a primeira macro deste funil pra começar a disparar
            </div>
            <button
              onClick={() => setCriando(true)}
              className="btn-ghost mt-2"
              style={{ borderColor: "var(--border-1)" }}
            >
              <Plus size={16} strokeWidth={1.75} aria-hidden />
              Criar primeira macro
            </button>
          </div>
        ) : (
          <div className="space-y-2">
            {ativas.map((m, i) => (
              <MacroRow
                key={m.id}
                indice={i}
                macro={m}
                ocupado={arquivandoId === m.id}
                onEditar={() => setEditando(m)}
                onArquivar={() => handleArquivar(m)}
              />
            ))}
          </div>
        )}
      </section>

      {arquivadas.length > 0 && (
        <section className="mt-12">
          <button
            onClick={() => setMostrarArquivadas((v) => !v)}
            className="flex w-full items-center gap-2 rounded-md text-left transition duration-150 hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
            aria-expanded={mostrarArquivadas}
          >
            <ChevronRight
              size={14}
              strokeWidth={1.75}
              aria-hidden
              style={{ color: "var(--text-3)" }}
              className={`shrink-0 transition duration-150 ${
                mostrarArquivadas ? "rotate-90" : ""
              }`}
            />
            <span className="label-tech">04 · Arquivadas</span>
            <span className="label num">({arquivadas.length})</span>
          </button>
          <div className="hr-glow mb-4 mt-1.5" />
          {mostrarArquivadas && (
            <div className="space-y-2">
              {arquivadas.map((m) => (
                <MacroRow
                  key={m.id}
                  macro={m}
                  arquivada
                  ocupado={reativandoId === m.id}
                  onReativar={() => handleReativar(m)}
                />
              ))}
            </div>
          )}
        </section>
      )}

      <Modal
        open={criandoFunil}
        onClose={() => setCriandoFunil(false)}
        title="Criar funil"
        travarOverlay
      >
        {criandoFunil && (
          <FunilConviteForm onSaved={aoCriarFunil} onCancel={() => setCriandoFunil(false)} />
        )}
      </Modal>

      <Modal
        open={editandoConvite && !!convite}
        onClose={() => setEditandoConvite(false)}
        title={`Mensagem de convite · ${rotuloFunil(funilAtivo)}`}
        travarOverlay
      >
        {editandoConvite && convite && (
          <FunilConviteForm
            initial={convite}
            onSaved={() => {
              setEditandoConvite(false);
              carregarConvites();
            }}
            onCancel={() => setEditandoConvite(false)}
          />
        )}
      </Modal>

      <Modal
        open={criando}
        onClose={() => setCriando(false)}
        title={`Nova macro · ${rotuloFunil(funilAtivo)}`}
        travarOverlay
      >
        <MacroForm
          funilLock={funilAtivo}
          onSubmit={handleCriar}
          onCancel={() => setCriando(false)}
        />
      </Modal>

      <Modal
        open={!!editando}
        onClose={() => setEditando(null)}
        title={editando ? `Editar: ${editando.titulo}` : ""}
        travarOverlay
      >
        {editando && (
          <MacroForm
            initial={editando}
            onSubmit={handleEditar}
            onCancel={() => setEditando(null)}
          />
        )}
      </Modal>
    </>
  );
}

interface RowProps {
  macro: Macro;
  arquivada?: boolean;
  ocupado?: boolean;
  /** Ordem na lista (só pra entrada escalonada). */
  indice?: number;
  onEditar?: () => void;
  onArquivar?: () => void;
  onReativar?: () => void;
}

function MacroRow({
  macro,
  arquivada,
  ocupado,
  indice = 0,
  onEditar,
  onArquivar,
  onReativar,
}: RowProps) {
  const faseLabel = FASES.find((f) => f.value === macro.fase)?.label ?? macro.fase;
  return (
    <div
      className={`reveal card flex flex-wrap items-start gap-4 p-5 sm:flex-nowrap ${
        arquivada ? "opacity-50" : ""
      }`}
      style={{ "--i": Math.min(indice, 12) } as CSSProperties}
    >
      {/* número da posição em círculo PRETO (arquivada: círculo claro) */}
      <div
        className="num flex h-10 w-10 shrink-0 items-center justify-center rounded-full border text-sm font-semibold"
        style={{
          background: arquivada ? "var(--bg-2)" : "var(--ink)",
          borderColor: arquivada ? "var(--border-1)" : "var(--ink)",
          color: arquivada ? "var(--text-3)" : "var(--on-ink)",
        }}
        title={`Posição ${macro.posicao} na ordem de envio do funil`}
      >
        {String(macro.posicao).padStart(2, "0")}
      </div>
      <div className="min-w-0 flex-1 basis-48">
        <div className="flex items-center gap-2">
          <div className="truncate font-medium" style={{ color: "var(--text-1)" }}>
            {macro.titulo}
          </div>
          <span className="funil-tag shrink-0">{faseLabel}</span>
        </div>
        <div className="mt-1 line-clamp-2 text-sm" style={{ color: "var(--text-2)" }}>
          {macro.template}
        </div>
        <div className="num mt-2 font-mono text-xs" style={{ color: "var(--text-3)" }}>
          {macro.codigo} · v{macro.versao}
          {macro.janela_min_dias != null && ` · janela ≥${macro.janela_min_dias}d`}
          {macro.janela_max_dias != null && ` ≤${macro.janela_max_dias}d`}
          {macro.offset_horas_antes_call != null && ` · ${macro.offset_horas_antes_call}h antes`}
        </div>
      </div>
      <div className="ml-auto flex shrink-0 gap-2">
        {!arquivada && (
          <>
            <button onClick={onEditar} className="btn-ghost text-xs" disabled={ocupado}>
              <Pencil size={16} strokeWidth={1.75} aria-hidden />
              Editar
            </button>
            <button onClick={onArquivar} className="btn-danger text-xs" disabled={ocupado}>
              {ocupado ? (
                <>
                  <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                  Arquivando...
                </>
              ) : (
                <>
                  <Archive size={16} strokeWidth={1.75} aria-hidden />
                  Arquivar
                </>
              )}
            </button>
          </>
        )}
        {arquivada && (
          <button onClick={onReativar} className="btn-ghost text-xs" disabled={ocupado}>
            {ocupado ? (
              <>
                <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                Reativando...
              </>
            ) : (
              <>
                <ArchiveRestore size={16} strokeWidth={1.75} aria-hidden />
                Reativar
              </>
            )}
          </button>
        )}
      </div>
    </div>
  );
}
