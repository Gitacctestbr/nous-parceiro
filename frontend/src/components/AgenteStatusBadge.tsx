import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgenteStatus } from "@/types/alerta";


const POLL_MS = 30_000;

/**
 * Badge de status do agente no header. Mesma linguagem visual do
 * WhatsappStatusBadge: status-pill branca do MONO com bolinha de status,
 * pulso apenas quando o agente esta ativo (ligado ou shadow).
 */
export function AgenteStatusBadge() {
  const [status, setStatus] = useState<AgenteStatus | null>(null);
  const [erro, setErro] = useState<string | null>(null);

  async function carregar() {
    try {
      const s = await api.agenteStatus();
      setStatus(s);
      setErro(null);
    } catch (e) {
      setErro((e as Error).message);
    }
  }

  useEffect(() => {
    carregar();
    const id = window.setInterval(carregar, POLL_MS);
    return () => window.clearInterval(id);
  }, []);

  if (erro) {
    return (
      <span className="status-pill is-danger" title={erro}>
        <i className="status-pill-dot" />
        Agente · erro
      </span>
    );
  }

  if (!status) {
    return (
      <span className="status-pill status-pill-muted">
        <i className="status-pill-dot animate-pulse-dot" />
        Agente · verificando…
      </span>
    );
  }

  // 3 estados visuais possiveis:
  // 1. autopilot OFF             → pausado (bolinha cinza, sem pulso)
  // 2. autopilot ON + shadow ON  → shadow (bolinha preta): gera mas nao envia
  // 3. autopilot ON + shadow OFF → ligado (bolinha verde): responde lead
  let chipCor = "";
  let dotPulse = "";
  let label = "pausado";
  let titulo = `autopilot OFF · cap turnos: ${status.cap_turnos}`;

  if (status.autopilot_ativo && status.shadow_mode) {
    chipCor = "is-ink";
    dotPulse = "animate-pulse-dot";
    label = "shadow";
    titulo = `autopilot ON · shadow ON (gera mas nao envia) · cap ${status.cap_turnos}`;
  } else if (status.autopilot_ativo && !status.shadow_mode) {
    chipCor = "is-ok";
    dotPulse = "animate-pulse-ok";
    label = "ligado";
    titulo = `autopilot ON · respondendo · cap ${status.cap_turnos}`;
  }

  return (
    <span className={`status-pill ${chipCor}`.trim()} title={titulo}>
      <i className={`status-pill-dot ${dotPulse}`.trim()} />
      Agente · {label}
    </span>
  );
}
