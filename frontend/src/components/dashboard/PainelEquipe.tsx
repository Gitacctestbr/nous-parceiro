import { useEffect, useRef, type CSSProperties } from "react";
import { LiquidBlob, usePrefersReducedMotion } from "@/components/motion";
import { rotuloFunil } from "@/lib/funis";
import type { MetricasResumo } from "@/types/metricas";
import { NumeroVivo, pct, plural } from "./numeros";


interface Linha {
  chave: string;
  nome: string;
  agendadas: number;
  realizadas: number;
  no_shows: number;
  decididas: number;
  show_rate: number | null;
}

/** show_rate do backend; se faltar (backend antigo), mesma conta: realizadas / decididas. */
function taxa(b: { realizadas: number; decididas: number; show_rate?: number | null }): number | null {
  if (b.show_rate !== undefined) return b.show_rate;
  return b.decididas > 0 ? b.realizadas / b.decididas : null;
}

function Coluna({ titulo, apoio, linhas }: { titulo: string; apoio: string; linhas: Linha[] }) {
  return (
    <div className="min-w-0">
      <h3 className="card-title">{titulo}</h3>
      <p className="mt-0.5 text-[12px] text-on-ink-3">{apoio}</p>
      {linhas.length === 0 ? (
        <p className="mt-5 text-sm text-on-ink-3">Nenhuma call no período.</p>
      ) : (
        <ul className="mt-5 space-y-4">
          {linhas.map((l, i) => {
            const sr = l.show_rate;
            return (
              <li key={l.chave}>
                <div className="flex items-baseline justify-between gap-3 text-[13px]">
                  <span className="truncate font-medium text-on-ink">{l.nome}</span>
                  <span className="num flex-none text-on-ink-2">{pct(sr)}</span>
                </div>
                <div
                  className="mt-2 h-[3px] overflow-hidden rounded-full"
                  style={{ background: "var(--line-ink)" }}
                  role="img"
                  aria-label={`Comparecimento ${pct(sr)}`}
                >
                  <div
                    className="grow-x h-full rounded-full"
                    style={
                      {
                        width: `${Math.round(Math.max(0, Math.min(1, sr ?? 0)) * 100)}%`,
                        background: "var(--on-ink)",
                        "--i": i,
                      } as CSSProperties
                    }
                  />
                </div>
                <div className="num mt-1.5 flex flex-wrap gap-x-3 text-[11.5px] text-on-ink-3">
                  <span>{plural(l.agendadas, "agendada", "agendadas")}</span>
                  <span>{plural(l.realizadas, "realizada", "realizadas")}</span>
                  <span>{l.no_shows} no-show</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Barras tipo equalizador: agendadas por semana, crescem no mount e respiram de leve. */
function Equalizador({ dados }: { dados: MetricasResumo }) {
  const reduzido = usePrefersReducedMotion();
  const serie = (dados.serie_semanal ?? []).slice(-8);
  const max = Math.max(1, ...serie.map((s) => s.agendadas));
  const barras = useRef<(HTMLDivElement | null)[]>([]);

  useEffect(() => {
    if (reduzido) return;
    const anims = barras.current
      .filter((el): el is HTMLDivElement => el !== null)
      .map((el, i) =>
        el.animate(
          [{ transform: "scaleY(1)" }, { transform: "scaleY(0.94)" }, { transform: "scaleY(1)" }],
          { duration: 3200 + (i % 4) * 650, delay: 900 + i * 120, iterations: Infinity, easing: "ease-in-out" },
        ),
      );
    return () => anims.forEach((a) => a.cancel());
  }, [reduzido, serie.length]);

  return (
    <div className="flex min-w-0 flex-col">
      <h3 className="card-title">Ritmo semanal</h3>
      <p className="mt-0.5 text-[12px] text-on-ink-3">Calls agendadas por semana</p>
      {serie.length === 0 ? (
        <p className="mt-5 text-sm text-on-ink-3">A série semanal aparece quando o servidor enviar.</p>
      ) : (
        <div
          className="mt-5 flex h-[150px] items-end gap-2"
          role="img"
          aria-label={serie.map((s) => `semana de ${s.semana.slice(8, 10)}/${s.semana.slice(5, 7)} ${s.agendadas}`).join(", ")}
        >
          {serie.map((s, i) => (
            <div key={s.semana} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1.5">
              <span className="num text-[11px] text-on-ink-2">{s.agendadas}</span>
              <div
                className="grow-y w-full max-w-[22px]"
                style={{ height: `${Math.max(4, (s.agendadas / max) * 100)}%`, "--i": i } as CSSProperties}
              >
                <div
                  ref={(el) => {
                    barras.current[i] = el;
                  }}
                  className="h-full w-full"
                  style={{
                    transformOrigin: "50% 100%",
                    background:
                      "repeating-linear-gradient(to top, var(--on-ink) 0 5px, transparent 5px 8px)",
                  }}
                />
              </div>
              <span className="num text-[10.5px] text-on-ink-3">
                {s.semana.slice(8, 10)}/{s.semana.slice(5, 7)}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Painel preto (o "Team" da referência): por funil, por closer e ritmo semanal. */
export function PainelEquipe({ dados }: { dados: MetricasResumo }) {
  const funis: Linha[] = dados.por_funil.map((b) => ({
    chave: b.funil,
    nome: rotuloFunil(b.funil),
    ...b,
    show_rate: taxa(b),
  }));
  const closers: Linha[] = dados.por_closer.map((b) => ({
    chave: b.closer,
    nome: b.closer,
    ...b,
    show_rate: taxa(b),
  }));

  return (
    <section className="panel-dark p-6 sm:p-8" aria-label="Desempenho por funil, por closer e por semana">
      <LiquidBlob className="absolute -right-24 -top-28 w-[460px] opacity-70" style={{ zIndex: 0 }} />
      <div className="mb-7 flex flex-wrap items-end justify-between gap-3">
        <div>
          <span className="label">Equipe</span>
          <h2 className="mt-1 text-[28px] font-light tracking-[-0.02em] text-on-ink">Quem faz a call acontecer</h2>
        </div>
        <span className="num text-[13px] text-on-ink-2">
          <NumeroVivo valor={dados.decididas} /> decididas no período
        </span>
      </div>
      <div className="grid gap-8 md:grid-cols-2 lg:grid-cols-3">
        <Coluna titulo="Por funil" apoio="Comparecimento final por origem" linhas={funis} />
        <Coluna titulo="Por closer" apoio="Comparecimento final por closer" linhas={closers} />
        <Equalizador dados={dados} />
      </div>
    </section>
  );
}
