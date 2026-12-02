import { useEffect, useRef, useState, type ReactNode } from "react";
import { Reveal, usePrefersReducedMotion } from "@/components/motion";

/** Rótulo de percentual inteiro; null vira "n/d". */
export function pct(v: number | null | undefined): string {
  if (v === null || v === undefined) return "n/d";
  return `${Math.round(v * 100)}%`;
}

export function plural(n: number, um: string, varios: string): string {
  return `${n} ${n === 1 ? um : varios}`;
}

/**
 * Número que conta suave (~900ms, ease-out). No mount parte do zero; quando o
 * valor muda (troca de período ou refetch silencioso) parte do valor que já
 * está na tela, então o painel nunca "pisca" de volta pro zero.
 */
export function useNumeroVivo(valor: number, duracao = 900): number {
  const reduzido = usePrefersReducedMotion();
  const [atual, setAtual] = useState(reduzido ? valor : 0);
  const atualRef = useRef(atual);
  atualRef.current = atual;

  useEffect(() => {
    if (reduzido || document.hidden || !Number.isFinite(valor)) {
      setAtual(valor);
      return;
    }
    const de = atualRef.current;
    if (de === valor) return;
    const inicio = performance.now();
    let raf = 0;
    const passo = (agora: number) => {
      const t = Math.min(1, (agora - inicio) / duracao);
      const eased = 1 - (1 - t) ** 3;
      setAtual(t >= 1 ? valor : de + (valor - de) * eased);
      if (t < 1) raf = requestAnimationFrame(passo);
    };
    raf = requestAnimationFrame(passo);
    return () => cancelAnimationFrame(raf);
  }, [valor, duracao, reduzido]);

  return atual;
}

/** Valor animado já formatado: inteiro, percentual (0-1) ou horas. */
export function NumeroVivo({
  valor,
  formato = "int",
}: {
  valor: number | null | undefined;
  formato?: "int" | "pct" | "horas";
}) {
  const alvo = valor ?? 0;
  const base = formato === "pct" ? alvo * 100 : alvo;
  const animado = useNumeroVivo(base);
  if (valor === null || valor === undefined) return <>n/d</>;
  const n = Math.round(animado);
  if (formato === "pct") return <>{n}%</>;
  if (formato === "horas") return <>{n}h</>;
  return <>{n}</>;
}

/** Card branco de KPI da fileira: rótulo, número que conta, linha de apoio. */
export function KpiCard({
  index,
  rotulo,
  valor,
  formato = "int",
  apoio,
  selo,
  tom = "neutro",
  titulo,
}: {
  index: number;
  rotulo: string;
  valor: number | null | undefined;
  formato?: "int" | "pct" | "horas";
  apoio?: ReactNode;
  selo?: ReactNode;
  tom?: "neutro" | "danger" | "ok";
  titulo?: string;
}) {
  const semDado = valor === null || valor === undefined;
  const cor = semDado
    ? "var(--text-3)"
    : tom === "danger"
      ? "var(--danger-soft)"
      : tom === "ok"
        ? "var(--ok-soft)"
        : "var(--text-1)";
  return (
    <Reveal index={index} className="card lift flex min-w-0 flex-col gap-3 p-5">
      <div className="flex items-start justify-between gap-2" title={titulo}>
        <span className="label">{rotulo}</span>
        {selo}
      </div>
      <span className="kpi-value" style={{ color: cor }}>
        <NumeroVivo valor={valor} formato={formato} />
      </span>
      {apoio && <span className="kpi-hint num leading-snug">{apoio}</span>}
    </Reveal>
  );
}
