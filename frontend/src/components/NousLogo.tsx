interface Props {
  size?: number;
  className?: string;
  /** true = lockup horizontal (ícone + wordmark "nous"); false = só o ícone. */
  wordmark?: boolean;
}

/**
 * Logo do Nous, redesign MONO (out/2026).
 * Monograma "N" em traço contínuo PRETO com nós de grafo nas pontas e uma
 * órbita tracejada cinza (rede + mente). Sem glow: o acento do tema é o preto.
 * `size` controla a ALTURA; no lockup a largura escala proporcionalmente.
 */
export function NousLogo({ size = 40, className, wordmark = false }: Props) {
  const icon = (
    <>
      <g transform="rotate(-22 32 32)">
        <ellipse
          cx="32"
          cy="32"
          rx="27.5"
          ry="10.5"
          fill="none"
          stroke="#8A8A8F"
          strokeOpacity=".55"
          strokeWidth="1.5"
          strokeDasharray="3.5 4.5"
        />
        <circle cx="4.5" cy="32" r="2.2" fill="#0A0A0A" />
      </g>
      <path
        d="M22 45 L22 19 L42 45 L42 19"
        fill="none"
        stroke="#0A0A0A"
        strokeWidth="4.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <g>
        {[
          [22, 19],
          [22, 45],
          [42, 45],
          [42, 19],
        ].map(([cx, cy]) => (
          <g key={`${cx}-${cy}`}>
            <circle cx={cx} cy={cy} r="4.3" fill="#FFFFFF" stroke="#0A0A0A" strokeWidth="1.5" />
            <circle cx={cx} cy={cy} r="1.7" fill="#0A0A0A" />
          </g>
        ))}
      </g>
    </>
  );

  if (!wordmark) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 64 64"
        className={className}
        role="img"
        aria-label="Nous"
      >
        {icon}
      </svg>
    );
  }

  return (
    <svg
      width={(size * 300) / 64}
      height={size}
      viewBox="0 0 300 64"
      className={className}
      role="img"
      aria-label="Nous"
    >
      {icon}
      {/* wordmark "nous" monoline (mesmos paths do lockup aprovado) */}
      <g
        transform="translate(78 15) scale(.62)"
        fill="none"
        stroke="#0A0A0A"
        strokeWidth="6"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M5 48 L5 8" />
        <path d="M5 27 C5 13 12 8 19 8 C26 8 33 13 33 27 L33 48" />
        <ellipse cx="69" cy="28" rx="16" ry="20" />
        <path d="M105 8 L105 29 C105 43 112 48 119 48 C126 48 133 43 133 29 L133 8" />
        <path d="M180 14 C176 8 163 7 159 12 C154 17 157 23 165 26 C173 29 179 33 177 40 C175 47 161 49 155 42" />
      </g>
    </svg>
  );
}
