import { AlertTriangle, ArrowRight, FlaskConical, WifiOff } from "lucide-react";
import { Link } from "react-router-dom";
import { minutosOffline, useChipStatus } from "@/hooks/useChipStatus";

/**
 * Banner global de estado do chip: visivel sem ser histerico.
 *
 * Regra (pos-incidente 2026-07-06, chip 1,5 dia fora sem ninguem saber):
 * - chip offline (close/connecting/refused/desconhecido) → banner de perigo
 *   em toda tela, com ha quanto tempo esta fora e o que isso significa.
 * - backend fora do ar → banner de perigo equivalente (sem status nao ha envio).
 * - modo mock → faixa discreta preta "simulacao" (em prod isso e grave; em dev
 *   e o esperado; em ambos, precisa estar VISIVEL).
 * - tudo ok → nao renderiza nada.
 */
export function ChipOfflineBanner() {
  const { status, erroRede } = useChipStatus();

  if (erroRede) {
    return (
      <div
        role="alert"
        className="mb-4 rounded-[20px] border px-4 py-3 sm:px-5"
        style={{ borderColor: "var(--danger-line)", background: "var(--card)", boxShadow: "var(--shadow-card)" }}
      >
        <div
          className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
        >
          <span
            className="flex items-center gap-2 font-semibold"
            style={{ color: "var(--danger-soft)" }}
          >
            <WifiOff size={16} className="shrink-0" aria-hidden />
            Backend fora do ar.
          </span>
          <span style={{ color: "var(--text-2)" }}>
            Nenhum status ou envio disponível: verifique o servidor do Nous.
          </span>
        </div>
      </div>
    );
  }

  if (!status) return null;

  if (status.mock) {
    return (
      <div
        className="mb-4 rounded-[20px] px-4 py-2.5 sm:px-5"
        style={{ background: "var(--ink)" }}
      >
        <div
          className="label flex items-center gap-2"
          style={{ color: "var(--on-ink-2)" }}
        >
          <FlaskConical size={13} aria-hidden />
          Modo simulação: nenhuma mensagem real é enviada
        </div>
      </div>
    );
  }

  if (status.conectado) return null;

  const min = minutosOffline(status);
  const tempo =
    min === null ? "" : min < 60 ? ` há ${min} min` : ` há ${Math.floor(min / 60)}h${String(min % 60).padStart(2, "0")}`;

  return (
    <div
      role="alert"
      className="mb-4 rounded-[20px] border px-4 py-3 sm:px-5"
      style={{ borderColor: "var(--danger-line)", background: "var(--card)", boxShadow: "var(--shadow-card)" }}
    >
      <div
        className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm"
      >
        <span
          className="num flex items-center gap-2 font-semibold"
          style={{ color: "var(--danger-soft)" }}
        >
          <AlertTriangle size={16} className="shrink-0" aria-hidden />
          Chip do WhatsApp desconectado{tempo}.
        </span>
        <span style={{ color: "var(--text-2)" }}>
          Todos os envios estão pausados (nada é perdido). O sistema tenta reconectar sozinho
          {typeof status.restarts_hoje === "number" && status.restarts_hoje > 0
            ? ` (${status.restarts_hoje}ª tentativa hoje)`
            : ""}
          .
        </span>
        <Link to="/conexao" className="btn-danger ml-auto px-3 text-xs font-semibold">
          Reconectar agora
          <ArrowRight size={14} strokeWidth={2} aria-hidden />
        </Link>
      </div>
    </div>
  );
}
