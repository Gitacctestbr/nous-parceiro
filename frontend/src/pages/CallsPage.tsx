import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, CalendarPlus, Link2, Loader2, Plus, RotateCcw } from "lucide-react";
import { api } from "@/lib/api";
import { rotuloFunil } from "@/lib/funis";
import { ESTADO_LABEL, type Call, type EstadoCall } from "@/types/call";

/**
 * Status pill por estado da call (mapa canonico do BRIEF-MONO.md):
 * is-ok = confirmada/realizada, is-ink = setup e cadencia rodando,
 * is-warn = precisa de atencao humana, is-danger = call perdida,
 * sem modificador = neutro.
 */
const ESTADO_PILL_UI: Record<EstadoCall, string> = {
  cadastrada: "status-pill-muted",
  grupo_criando: "is-ink",
  grupo_criado: "is-ink",
  em_cadencia: "is-ink",
  confirmada: "is-ok",
  ambigua: "is-warn",
  sem_resposta: "is-warn",
  call_realizada: "is-ok",
  no_show: "is-danger",
  cancelada: "status-pill-muted",
};

const FILTROS = [
  { v: "futuras", l: "Futuras" },
  { v: "passadas", l: "Passadas" },
  { v: "todas", l: "Todas" },
] as const;

type Filtro = (typeof FILTROS)[number]["v"];

function formatarData(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function funilLabel(value: string): string {
  return rotuloFunil(value);
}

export function CallsPage() {
  const [calls, setCalls] = useState<Call[]>([]);
  const [carregando, setCarregando] = useState(true);
  const [erro, setErro] = useState<string | null>(null);
  const [filtro, setFiltro] = useState<Filtro>("futuras");

  async function carregar() {
    setCarregando(true);
    setErro(null);
    try {
      const params: { futuras?: boolean } = {};
      if (filtro === "futuras") params.futuras = true;
      if (filtro === "passadas") params.futuras = false;
      const data = await api.listarCalls(params);
      setCalls(data);
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setCarregando(false);
    }
  }

  useEffect(() => {
    carregar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filtro]);

  return (
    <>
      <header className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="page-title">Calls</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-2)" }}>
            Reuniões agendadas e o estado de cada uma no funil de pré-vendas.
          </p>
        </div>
        <Link to="/calls/nova" className="btn-primary shrink-0">
          <Plus size={16} strokeWidth={1.75} aria-hidden />
          Nova call
        </Link>
      </header>

      <div className="label-tech">01 · Filtro</div>
      <div className="hr-glow mb-4 mt-1.5" aria-hidden />
      <div
        role="group"
        aria-label="Filtrar calls por período"
        className="mb-8 inline-flex items-center gap-1"
      >
        {FILTROS.map((opt) => (
          <button
            key={opt.v}
            type="button"
            aria-pressed={filtro === opt.v}
            onClick={() => setFiltro(opt.v)}
            className={`nav-pill min-h-10 ${filtro === opt.v ? "nav-pill-active" : ""}`}
          >
            {opt.l}
          </button>
        ))}
      </div>

      <div className="flex items-baseline justify-between">
        <div className="label-tech">02 · Calls</div>
        {!carregando && !erro && (
          <span className="num font-mono text-[11px]" style={{ color: "var(--text-3)" }}>
            {calls.length} {calls.length === 1 ? "registro" : "registros"}
          </span>
        )}
      </div>
      <div className="hr-glow mb-4 mt-1.5" aria-hidden />

      {carregando ? (
        <div
          className="flex items-center justify-center gap-2 py-12 text-sm"
          style={{ color: "var(--text-2)" }}
        >
          <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
          Carregando calls...
        </div>
      ) : erro ? (
        <div
          className="flex items-start gap-3 p-5"
          style={{
            border: "1px solid var(--danger-line)",
            background: "var(--danger-bg)",
            borderRadius: "var(--r-card-sm)",
          }}
        >
          <AlertTriangle
            size={16}
            strokeWidth={1.75}
            className="mt-0.5 shrink-0"
            style={{ color: "var(--danger-soft)" }}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium" style={{ color: "var(--danger-soft)" }}>
              Não foi possível carregar as calls
            </div>
            <div
              className="mt-1 break-words font-mono text-xs"
              style={{ color: "var(--danger-soft)" }}
            >
              {erro}
            </div>
          </div>
          <button type="button" onClick={carregar} className="btn-ghost shrink-0">
            <RotateCcw size={16} strokeWidth={1.75} aria-hidden />
            Tentar novamente
          </button>
        </div>
      ) : calls.length === 0 ? (
        <div className="card flex flex-col items-center gap-3 px-8 py-16 text-center">
          <div
            className="flex h-12 w-12 items-center justify-center rounded-full"
            style={{ background: "var(--glass-2)", border: "1px solid var(--border-1)" }}
          >
            <CalendarPlus
              size={20}
              strokeWidth={1.75}
              style={{ color: "var(--text-3)" }}
              aria-hidden
            />
          </div>
          <div>
            <div className="text-base font-medium" style={{ color: "var(--text-1)" }}>
              Nenhuma call por aqui
            </div>
            <div className="mt-1 text-sm" style={{ color: "var(--text-3)" }}>
              Quando você agendar uma reunião com um lead, ela aparece aqui.
            </div>
          </div>
          <Link
            to="/calls/nova"
            className="btn-ghost mt-2"
            style={{ border: "1px solid var(--border-1)" }}
          >
            <Plus size={16} strokeWidth={1.75} aria-hidden />
            Criar primeira call
          </Link>
        </div>
      ) : (
        <div className="card p-2.5 sm:p-3">
          <div className="space-y-2">
            {calls.map((c, i) => (
              <div
                key={c.id}
                className="reveal"
                style={{ "--i": Math.min(i, 12) } as CSSProperties}
              >
                <CallRow call={c} />
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  );
}

function CallRow({ call }: { call: Call }) {
  const dataHora = new Date(call.data_hora);
  return (
    <Link
      to={`/calls/${call.id}`}
      className="lift flex items-center gap-3 p-2.5 pr-4 sm:gap-4"
      style={{
        background: "var(--card)",
        border: "1px solid var(--border-2)",
        borderRadius: "var(--r-panel)",
      }}
    >
      <div
        className="flex h-14 w-14 shrink-0 flex-col items-center justify-center rounded-full text-center sm:h-16 sm:w-16"
        style={{ background: "var(--ink)", color: "var(--on-ink)" }}
      >
        <div className="num text-lg font-light leading-none tracking-tight sm:text-xl">
          {dataHora.getDate().toString().padStart(2, "0")}
        </div>
        <div
          className="mt-0.5 text-[10px] font-medium uppercase tracking-[0.08em]"
          style={{ color: "var(--on-ink-2)" }}
        >
          {dataHora.toLocaleDateString("pt-BR", { month: "short" }).replace(".", "")}
        </div>
      </div>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <div
            className="min-w-0 truncate text-[15px] font-semibold tracking-tight"
            style={{ color: "var(--text-1)" }}
          >
            {call.lead.nome}
          </div>
          <span className={`status-pill shrink-0 ${ESTADO_PILL_UI[call.estado]}`}>
            <i className="status-pill-dot" aria-hidden />
            {ESTADO_LABEL[call.estado]}
          </span>
          {call.origem_registro === "retroativo" && (
            <span className="funil-tag shrink-0">retroativa</span>
          )}
        </div>
        <div
          className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm"
          style={{ color: "var(--text-2)" }}
        >
          <span className="num font-medium" style={{ color: "var(--text-1)" }}>
            {dataHora.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}
          </span>
          <span className="num font-mono text-xs">{call.lead.numero_whatsapp}</span>
          <span className="funil-tag">
            {funilLabel(call.funil)}
            {call.funil_texto_livre ? `: ${call.funil_texto_livre}` : ""}
          </span>
          {call.link_call && (
            <span
              className="inline-flex items-center gap-1 text-xs"
              style={{ color: "var(--text-2)" }}
            >
              <Link2 size={14} strokeWidth={1.75} aria-hidden />
              link cadastrado
            </span>
          )}
        </div>
        {call.contexto && (
          <div className="mt-1 line-clamp-1 text-xs" style={{ color: "var(--text-3)" }}>
            {call.contexto}
          </div>
        )}
      </div>

      <div className="hidden shrink-0 text-right md:block">
        <div className="label">criada</div>
        <div className="num mt-1 text-xs" style={{ color: "var(--text-2)" }}>
          {formatarData(call.created_at)}
        </div>
      </div>
    </Link>
  );
}
