import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, CalendarDays, CalendarPlus, Loader2, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { Reveal } from "@/components/motion";
import { AgendaTimeline } from "@/components/dashboard/AgendaTimeline";
import { TendenciaCard } from "@/components/dashboard/TendenciaCard";
import { PainelEquipe } from "@/components/dashboard/PainelEquipe";
import { KpiCard, pct, plural } from "@/components/dashboard/numeros";
import type { Call } from "@/types/call";
import type { MetricasResumo } from "@/types/metricas";

type Periodo = "semana" | "mes" | "30d" | "tudo";

const PERIODOS: { value: Periodo; label: string }[] = [
  { value: "semana", label: "Esta semana" },
  { value: "mes", label: "Este mês" },
  { value: "30d", label: "Últimos 30 dias" },
  { value: "tudo", label: "Tudo" },
];

/** Refetch silencioso: os números se atualizam sozinhos, sem piscar. */
const INTERVALO_MS = 60_000;

/** Janela [de, ate) em horário local, convertida pra ISO UTC. */
function janelaDoPeriodo(p: Periodo): { de: string | null; ate: string | null } {
  if (p === "tudo") return { de: null, ate: null };
  const agora = new Date();
  if (p === "30d") {
    const de = new Date(agora.getTime() - 30 * 24 * 60 * 60000);
    return { de: de.toISOString(), ate: agora.toISOString() };
  }
  if (p === "mes") {
    const de = new Date(agora.getFullYear(), agora.getMonth(), 1);
    const ate = new Date(agora.getFullYear(), agora.getMonth() + 1, 1);
    return { de: de.toISOString(), ate: ate.toISOString() };
  }
  // semana: segunda 00:00 até a próxima segunda (inclui as calls que ainda vêm)
  const diaSemana = (agora.getDay() + 6) % 7; // 0 = segunda
  const segunda = new Date(agora.getFullYear(), agora.getMonth(), agora.getDate() - diaSemana);
  const proxSegunda = new Date(segunda.getTime() + 7 * 24 * 60 * 60000);
  return { de: segunda.toISOString(), ate: proxSegunda.toISOString() };
}

export function DashboardPage() {
  const [periodo, setPeriodo] = useState<Periodo>("mes");
  const [dados, setDados] = useState<MetricasResumo | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [erro, setErro] = useState<string | null>(null);
  const [recarregarKey, setRecarregarKey] = useState(0);

  const [agenda, setAgenda] = useState<Call[] | null>(null);
  const [agendaCarregando, setAgendaCarregando] = useState(true);
  const [agendaErro, setAgendaErro] = useState<string | null>(null);

  // carga "de verdade": troca de período ou "tentar de novo"
  useEffect(() => {
    let vivo = true;
    setCarregando(true);
    setErro(null);
    const { de, ate } = janelaDoPeriodo(periodo);
    api
      .metricasResumo(de, ate)
      .then((r) => {
        if (vivo) setDados(r);
      })
      .catch((e) => {
        if (vivo) {
          setErro(e instanceof Error ? e.message : String(e));
          // Nunca deixar numero de OUTRO periodo sob o seletor novo
          setDados(null);
        }
      })
      .finally(() => {
        if (vivo) setCarregando(false);
      });
    return () => {
      vivo = false;
    };
  }, [periodo, recarregarKey]);

  // refetch silencioso do MESMO período; trocar de período cancela (vivo=false)
  useEffect(() => {
    let vivo = true;
    const t = window.setInterval(() => {
      if (document.hidden) return;
      const { de, ate } = janelaDoPeriodo(periodo);
      api
        .metricasResumo(de, ate)
        .then((r) => {
          if (!vivo) return;
          setDados(r);
          setErro(null);
        })
        .catch(() => {
          /* silencioso: mantém o que está na tela; a carga principal mostra o erro */
        });
    }, INTERVALO_MS);
    return () => {
      vivo = false;
      window.clearInterval(t);
    };
  }, [periodo]);

  // agenda dos próximos dias (só leitura), também atualizada a cada minuto
  useEffect(() => {
    let vivo = true;
    // A 1a carga sempre roda: so o refetch periodico respeita aba oculta
    // (senao abrir o painel em segundo plano deixava "Lendo a agenda" preso).
    const carregar = (forcar = false) => {
      if (document.hidden && !forcar) return;
      api
        .listarCalls({ futuras: true })
        .then((r) => {
          if (!vivo) return;
          setAgenda(r);
          setAgendaErro(null);
        })
        .catch((e) => {
          if (vivo) setAgendaErro(e instanceof Error ? e.message : String(e));
        })
        .finally(() => {
          if (vivo) setAgendaCarregando(false);
        });
    };
    carregar(true);
    const t = window.setInterval(() => carregar(), INTERVALO_MS);
    return () => {
      vivo = false;
      window.clearInterval(t);
    };
  }, []);

  const hoje = new Date().toLocaleDateString("pt-BR", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });

  return (
    <>
      <header className="mb-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            <h1 className="page-title">Dashboard</h1>
            <p className="label mt-2 flex items-center gap-2">
              <CalendarDays size={14} strokeWidth={1.6} aria-hidden />
              {hoje}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div
              role="group"
              aria-label="Período"
              className="no-scrollbar flex max-w-full overflow-x-auto rounded-full p-1"
              style={{ background: "var(--glass-2)" }}
            >
              {PERIODOS.map((p) => {
                const ativo = periodo === p.value;
                return (
                  <button
                    key={p.value}
                    type="button"
                    onClick={() => setPeriodo(p.value)}
                    aria-pressed={ativo}
                    className="whitespace-nowrap rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-[background-color,color,box-shadow] duration-150"
                    style={{
                      background: ativo ? "var(--card)" : "transparent",
                      color: ativo ? "var(--text-1)" : "var(--text-2)",
                      boxShadow: ativo ? "var(--shadow-card)" : "none",
                    }}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>
            <Link to="/calls/retroativa" className="btn-ghost text-sm">
              <CalendarPlus size={15} strokeWidth={1.75} aria-hidden />
              Registrar call passada
            </Link>
          </div>
        </div>
        <div className="mt-5 h-px w-full" style={{ background: "var(--border-1)" }} aria-hidden />
      </header>

      {erro && (
        <div
          role="alert"
          className="mb-6 flex items-start justify-between gap-3 p-4 text-sm"
          style={{
            border: "1px solid var(--danger-line)",
            background: "var(--danger-bg)",
            borderRadius: "var(--r-ctl)",
            color: "var(--danger-soft)",
          }}
        >
          <span className="flex items-start gap-2">
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            {erro}
          </span>
          <button
            type="button"
            className="btn-ghost shrink-0 px-2 py-1 text-xs"
            onClick={() => setRecarregarKey((k) => k + 1)}
          >
            <RefreshCw size={13} strokeWidth={1.75} aria-hidden />
            tentar de novo
          </button>
        </div>
      )}

      {/* agenda + tendência */}
      <div className="grid gap-4 lg:grid-cols-12">
        <Reveal index={0} className="card min-w-0 p-5 sm:p-6 lg:col-span-8">
          <AgendaTimeline calls={agenda} carregando={agendaCarregando} erro={agendaErro} />
        </Reveal>
        <Reveal index={1} className="card min-w-0 p-5 sm:p-6 lg:col-span-4">
          {dados ? (
            <div className={carregando ? "h-full opacity-60 transition-opacity" : "h-full transition-opacity"}>
              <TendenciaCard dados={dados} />
            </div>
          ) : (
            <div className="flex h-full min-h-[200px] items-center gap-2 text-sm" style={{ color: "var(--text-3)" }}>
              {carregando ? (
                <>
                  <Loader2 size={16} className="animate-spin" aria-hidden />
                  Calculando métricas
                </>
              ) : (
                "Sem métricas pra mostrar."
              )}
            </div>
          )}
        </Reveal>
      </div>

      {dados && (
        <div className={carregando ? "opacity-60 transition-opacity" : "transition-opacity"}>
          {/* painel preto: funil, closer, ritmo semanal */}
          <Reveal index={2} className="mt-4">
            <PainelEquipe dados={dados} />
          </Reveal>

          {/* fileira de KPIs */}
          <section aria-label="Indicadores do período" className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
            <KpiCard
              index={3}
              rotulo="No-show"
              valor={
                // complemento do herói ARREDONDADO: os dois cards somam 100 na tela
                // (sem isso 1/8 aparecia 13% + 88% = 101%)
                dados.show_rate_primeira != null
                  ? (100 - Math.round(dados.show_rate_primeira * 100)) / 100
                  : dados.taxa_no_show
              }
              formato="pct"
              tom="danger"
              apoio={`${plural(dados.no_shows, "call", "calls")} sem o lead na 1ª data`}
            />
            <KpiCard
              index={4}
              rotulo="Recuperadas"
              valor={dados.recuperadas}
              tom="ok"
              apoio={
                dados.taxa_recuperacao === null
                  ? "na remarcação"
                  : `${pct(dados.taxa_recuperacao)} dos no-shows voltaram`
              }
            />
            <KpiCard
              index={5}
              rotulo="Agendadas no período"
              valor={dados.agendadas}
              apoio={`${dados.futuras_7d} nos próximos 7 dias`}
            />
            <KpiCard
              index={6}
              rotulo="Entrada no grupo"
              valor={dados.taxa_entrada_grupo}
              formato="pct"
              apoio="leads que entraram no grupo da call"
            />
            <KpiCard
              index={7}
              rotulo="Cadastro até a call"
              valor={dados.tempo_medio_criacao_call_horas}
              formato="horas"
              apoio="tempo médio de antecedência"
            />
          </section>

          {/* rodapé discreto */}
          <div
            className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs"
            style={{ color: "var(--text-3)" }}
          >
            <span className="num flex items-center gap-2">
              <span className="live-dot" aria-hidden />
              atualizado{" "}
              {new Date(dados.gerado_em).toLocaleTimeString("pt-BR", {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </span>
            <span>os números se renovam sozinhos a cada minuto</span>
            {dados.canceladas > 0 && (
              <span className="num">{plural(dados.canceladas, "cancelada", "canceladas")} no período</span>
            )}
          </div>
        </div>
      )}
    </>
  );
}
