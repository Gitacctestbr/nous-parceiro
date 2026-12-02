import { useMemo } from "react";
import type { MetricasResumo, PontoSemanal } from "@/types/metricas";
import { NumeroVivo, pct } from "./numeros";

/** Comparecimento na 1ª data de uma semana: quem não deu no-show entre as decididas. */
function taxaPrimeira(p: PontoSemanal): number | null {
  if (p.decididas <= 0) return null;
  return Math.max(0, Math.min(1, (p.decididas - p.no_shows) / p.decididas));
}

function ddmm(iso: string): string {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}

const W = 240;
const H = 72;

/** Linha fina da taxa semanal, eixo fixo de 0 a 100% (não exagera oscilação pequena). */
function LinhaSemanal({ pontos }: { pontos: { semana: string; taxa: number }[] }) {
  const coords = pontos.map((p, i): [number, number] => [
    pontos.length === 1 ? W / 2 : (i / (pontos.length - 1)) * W,
    6 + (1 - p.taxa) * (H - 12),
  ]);
  const d = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const ultimo = coords[coords.length - 1];
  const descricao = pontos.map((p) => `semana de ${ddmm(p.semana)} ${Math.round(p.taxa * 100)}%`).join(", ");
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      width="100%"
      height={H}
      className="block overflow-visible"
      role="img"
      aria-label={`Comparecimento na 1ª data por semana, ${descricao}`}
    >
      {[0.25, 0.5, 0.75].map((f) => (
        <line
          key={f}
          x1="0"
          x2={W}
          y1={6 + f * (H - 12)}
          y2={6 + f * (H - 12)}
          stroke="var(--grid-dash)"
          strokeDasharray="2 4"
          vectorEffect="non-scaling-stroke"
        />
      ))}
      <g className="draw-clip">
        <path d={`${d} L${ultimo[0]},${H} L${coords[0][0]},${H} Z`} fill="var(--chart-fill)" />
        <path
          d={d}
          fill="none"
          stroke="var(--chart-stroke)"
          strokeWidth="1.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      </g>
    </svg>
  );
}

/** Card "Tendência": KPI herói (comparecimento na 1ª data) + linha semanal + legenda. */
export function TendenciaCard({ dados }: { dados: MetricasResumo }) {
  const temPrimeira = dados.show_rate_primeira !== undefined;
  const heroi = temPrimeira ? dados.show_rate_primeira ?? null : dados.show_rate;

  const pontos = useMemo(
    () =>
      (dados.serie_semanal ?? [])
        .map((p) => ({ semana: p.semana, taxa: taxaPrimeira(p) }))
        .filter((p): p is { semana: string; taxa: number } => p.taxa !== null)
        .slice(-10),
    [dados.serie_semanal],
  );

  const delta =
    pontos.length >= 2
      ? Math.round((pontos[pontos.length - 1].taxa - pontos[pontos.length - 2].taxa) * 100)
      : null;

  const legenda: { rotulo: string; valor: number; cor: string }[] = [
    { rotulo: "Realizadas", valor: dados.realizadas, cor: "var(--ink)" },
    { rotulo: "No-show", valor: dados.no_shows, cor: "var(--danger)" },
    { rotulo: "Recuperadas", valor: dados.recuperadas, cor: "var(--text-3)" },
  ];

  return (
    <div className="flex h-full min-w-0 flex-col gap-4">
      <div>
        <span className="label">Tendência</span>
        <h2 className="card-title mt-1">
          {temPrimeira ? "Comparecimento na 1ª data" : "Comparecimento"}
        </h2>
      </div>

      <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <span
          className="num"
          style={{
            fontSize: 52,
            fontWeight: 300,
            letterSpacing: "-0.04em",
            lineHeight: 0.95,
            color: heroi === null ? "var(--text-3)" : "var(--text-1)",
          }}
        >
          <NumeroVivo valor={heroi} formato="pct" />
        </span>
        <div className="flex flex-col gap-1 pb-1">
          {temPrimeira && (
            <span className="num text-[12.5px]" style={{ color: "var(--text-2)" }}>
              {pct(dados.show_rate)} final, com recuperadas
            </span>
          )}
          {delta !== null && (
            <span
              className={`kpi-delta self-start ${delta > 0 ? "delta-up" : delta < 0 ? "delta-down" : ""}`}
              title="Comparação entre as duas últimas semanas com call decidida"
            >
              {delta > 0 ? "+" : ""}
              {delta} pts vs semana anterior
            </span>
          )}
        </div>
      </div>

      <div className="min-h-[72px]">
        {pontos.length >= 2 ? (
          <>
            <LinhaSemanal pontos={pontos} />
            <div className="num mt-1 flex justify-between text-[11px]" style={{ color: "var(--text-3)" }}>
              <span>{ddmm(pontos[0].semana)}</span>
              <span>{ddmm(pontos[pontos.length - 1].semana)}</span>
            </div>
          </>
        ) : (
          <p className="pt-4 text-[12.5px] leading-snug" style={{ color: "var(--text-3)" }}>
            {heroi === null
              ? "Sem call decidida no período."
              : "A linha semanal aparece quando o período tiver 2 semanas ou mais com call decidida."}
          </p>
        )}
      </div>

      <ul className="mt-auto space-y-2.5">
        {legenda.map((l) => (
          <li key={l.rotulo} className="flex items-center justify-between gap-3 text-[13px]">
            <span className="flex items-center gap-2.5" style={{ color: "var(--text-2)" }}>
              <span aria-hidden className="h-1.5 w-1.5 rounded-full" style={{ background: l.cor }} />
              {l.rotulo}
            </span>
            <span className="num font-medium" style={{ color: "var(--text-1)" }}>
              <NumeroVivo valor={l.valor} />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
