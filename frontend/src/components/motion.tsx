import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ElementType,
  type ReactNode,
} from "react";

/* Primitivas de motion do tema MONO. Zero dependência; tudo respeita
   prefers-reduced-motion (estado final direto, nada contínuo). */

const MQ_REDUZIDO = "(prefers-reduced-motion: reduce)";

/** true quando o sistema pede menos movimento (reage a mudança ao vivo). */
export function usePrefersReducedMotion(): boolean {
  const [reduzido, setReduzido] = useState(() =>
    typeof window !== "undefined" && window.matchMedia ? window.matchMedia(MQ_REDUZIDO).matches : false,
  );
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia(MQ_REDUZIDO);
    const onChange = () => setReduzido(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return reduzido;
}

/** Conta de 0 até `valor` (ease-out, ~900ms) no mount e a cada troca de valor; reduced-motion devolve o valor direto. */
export function useCountUp(
  valor: number,
  { duracao = 900, casas = 0 }: { duracao?: number; casas?: number } = {},
): number {
  const reduzido = usePrefersReducedMotion();
  const [atual, setAtual] = useState(reduzido ? valor : 0);
  const raf = useRef<number | null>(null);

  useEffect(() => {
    const fator = 10 ** casas;
    if (reduzido || document.hidden || !Number.isFinite(valor) || duracao <= 0) {
      setAtual(valor);
      return;
    }
    const inicio = performance.now();
    const passo = (agora: number) => {
      const t = Math.min(1, (agora - inicio) / duracao);
      const eased = 1 - (1 - t) ** 3;
      setAtual(t >= 1 ? valor : Math.round(valor * eased * fator) / fator);
      if (t < 1) raf.current = requestAnimationFrame(passo);
    };
    raf.current = requestAnimationFrame(passo);
    return () => {
      if (raf.current !== null) cancelAnimationFrame(raf.current);
    };
  }, [valor, duracao, casas, reduzido]);

  return atual;
}

/** Wrapper de entrada escalonada: sobe 8px com fade, atraso = index × 60ms (classe .reveal). */
export function Reveal({
  index = 0,
  as,
  className = "",
  style,
  children,
}: {
  index?: number;
  as?: ElementType;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}) {
  const Tag = as ?? "div";
  return (
    <Tag className={`reveal ${className}`.trim()} style={{ ...style, "--i": index } as CSSProperties}>
      {children}
    </Tag>
  );
}

/* 3 formas com a MESMA estrutura de comandos (exigência do morph SMIL) */
const FORMAS = [
  "M100,22 C143,22 178,57 178,100 C178,143 143,178 100,178 C57,178 22,143 22,100 C22,57 57,22 100,22 Z",
  "M104,26 C150,16 184,62 172,106 C162,150 130,182 90,174 C48,166 16,136 26,94 C36,52 62,34 104,26 Z",
  "M98,18 C138,26 172,50 178,96 C184,140 152,174 108,182 C64,190 28,152 22,110 C16,66 56,10 98,18 Z",
];

/** Forma líquida SVG que morfa devagar (~12s) e respira; cinza sobre preto, pro .panel-dark. Posicione via className. */
export function LiquidBlob({ className = "", style }: { className?: string; style?: CSSProperties }) {
  const reduzido = usePrefersReducedMotion();
  const uid = useId().replace(/:/g, "");
  const valores = `${FORMAS[0]};${FORMAS[1]};${FORMAS[2]};${FORMAS[0]}`;
  const splines = "0.45 0 0.55 1;0.45 0 0.55 1;0.45 0 0.55 1";
  return (
    <svg
      viewBox="0 0 200 200"
      className={`pointer-events-none ${className}`.trim()}
      style={style}
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <radialGradient id={`lb-fill-${uid}`} cx="38%" cy="32%" r="70%">
          <stop offset="0" stopColor="#ffffff" stopOpacity="0.34" />
          <stop offset="0.45" stopColor="#8a8a8f" stopOpacity="0.16" />
          <stop offset="1" stopColor="#3a3a3f" stopOpacity="0.04" />
        </radialGradient>
        <linearGradient id={`lb-edge-${uid}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#ffffff" stopOpacity="0.45" />
          <stop offset="1" stopColor="#ffffff" stopOpacity="0.04" />
        </linearGradient>
      </defs>
      <g className="liquid">
        <path d={FORMAS[0]} fill={`url(#lb-fill-${uid})`} stroke={`url(#lb-edge-${uid})`} strokeWidth="1">
          {!reduzido && (
            <animate
              attributeName="d"
              dur="12s"
              repeatCount="indefinite"
              values={valores}
              calcMode="spline"
              keyTimes="0;0.33;0.66;1"
              keySplines={splines}
            />
          )}
        </path>
        <path
          d={FORMAS[1]}
          fill="none"
          stroke="#ffffff"
          strokeOpacity="0.12"
          strokeWidth="0.8"
          transform="translate(100 100) scale(0.72) translate(-100 -100)"
        >
          {!reduzido && (
            <animate
              attributeName="d"
              dur="15s"
              repeatCount="indefinite"
              values={`${FORMAS[1]};${FORMAS[2]};${FORMAS[0]};${FORMAS[1]}`}
              calcMode="spline"
              keyTimes="0;0.33;0.66;1"
              keySplines={splines}
            />
          )}
        </path>
      </g>
    </svg>
  );
}

/** Caminho suave (Catmull-Rom → Bézier) pelos pontos dados. */
function caminhoSuave(pts: [number, number][]): string {
  if (pts.length === 0) return "";
  let d = `M${pts[0][0].toFixed(2)},${pts[0][1].toFixed(2)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] ?? p2;
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C${c1x.toFixed(2)},${c1y.toFixed(2)} ${c2x.toFixed(2)},${c2y.toFixed(2)} ${p2[0].toFixed(2)},${p2[1].toFixed(2)}`;
  }
  return d;
}

/** Linha fina preta (1.5px) que se desenha no mount, área com gradiente cinza 6%; largura fluida via viewBox. */
export function Sparkline({
  pontos,
  altura = 48,
  className = "",
  cor = "var(--chart-stroke)",
  rotulo,
}: {
  pontos: number[];
  /** altura em px do SVG (a largura acompanha o contêiner) */
  altura?: number;
  className?: string;
  cor?: string;
  /** descrição pra leitor de tela; sem ela o gráfico fica aria-hidden */
  rotulo?: string;
}) {
  const uid = useId().replace(/:/g, "");
  const W = 200;
  const H = 48;
  const PAD = 3;
  const { linha, area } = useMemo(() => {
    const vals = pontos.filter((v) => Number.isFinite(v));
    if (vals.length < 2) return { linha: "", area: "" };
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const faixa = max - min || 1;
    const pts = vals.map((v, i): [number, number] => [
      (i / (vals.length - 1)) * W,
      max === min ? H / 2 : PAD + (1 - (v - min) / faixa) * (H - PAD * 2),
    ]);
    const l = caminhoSuave(pts);
    return { linha: l, area: `${l} L${W},${H} L0,${H} Z` };
  }, [pontos]);

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      width="100%"
      height={altura}
      className={`block overflow-visible ${className}`.trim()}
      role={rotulo ? "img" : undefined}
      aria-label={rotulo}
      aria-hidden={rotulo ? undefined : true}
    >
      <defs>
        <linearGradient id={`sp-area-${uid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#0a0a0a" stopOpacity="0.06" />
          <stop offset="1" stopColor="#0a0a0a" stopOpacity="0" />
        </linearGradient>
      </defs>
      {linha && (
        <g className="draw-clip">
          <path d={area} fill={`url(#sp-area-${uid})`} stroke="none" />
          <path
            d={linha}
            fill="none"
            stroke={cor}
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        </g>
      )}
    </svg>
  );
}
