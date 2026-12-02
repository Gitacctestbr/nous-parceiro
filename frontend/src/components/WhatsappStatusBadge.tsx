import { minutosOffline, useChipStatus } from "@/hooks/useChipStatus";

/**
 * Badge de status do chip no header. Usa o poller compartilhado
 * (useChipStatus): o mesmo snapshot do banner global.
 *
 * Pos-incidente 2026-07-06: 'connecting' NAO e mais tratado como estado
 * benigno. Chip que nao esta 'open' esta FORA: a cor e de problema, e o
 * tempo fora aparece. O banner global (ChipOfflineBanner) e o alarme
 * principal; este badge e o detalhe tecnico persistente.
 * Visual: status-pill branca do MONO (bolinha colorida so quando e
 * informacao); instancia e detalhe tecnico moram no title.
 */
export function WhatsappStatusBadge() {
  const { status, erroRede } = useChipStatus();

  if (!status && !erroRede) {
    return (
      <span className="status-pill status-pill-muted">
        <i className="status-pill-dot animate-pulse-dot" />
        WhatsApp · verificando…
      </span>
    );
  }

  if (erroRede) {
    return (
      <span className="status-pill is-danger" title={erroRede}>
        <i className="status-pill-dot" />
        Backend · offline
      </span>
    );
  }
  if (!status) return null;

  let chipCor = "";
  let dotPulse = "";
  let label: string = status.state;
  let titulo: string | undefined = status.erro ?? status.detalhe ?? undefined;

  if (status.mock) {
    chipCor = "is-ink";
    label = "mock (dev)";
    titulo = "modo desenvolvimento: sem chip real";
  } else if (status.conectado) {
    chipCor = "is-ok";
    dotPulse = "animate-pulse-ok";
    label = "conectado";
  } else {
    // close, connecting, refused, desconhecido: TUDO e problema
    chipCor = "is-danger";
    dotPulse = "animate-pulse-dot";
    const min = minutosOffline(status);
    label = status.state === "connecting" ? "reconectando" : "desconectado";
    if (min !== null) label += ` ${min}min`;
  }

  const tituloFinal =
    [status.instancia ?? undefined, titulo].filter(Boolean).join(" · ") || undefined;

  return (
    <span className={`status-pill ${chipCor}`.trim()} title={tituloFinal}>
      <i className={`status-pill-dot ${dotPulse}`.trim()} />
      WhatsApp · {label}
    </span>
  );
}
