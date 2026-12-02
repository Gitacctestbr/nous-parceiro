import { useEffect, useState } from "react";
import { api } from "@/lib/api";

export type ChipStatus = Awaited<ReturnType<typeof api.whatsappStatus>>;

const POLL_MS = 20_000;

/**
 * Poller COMPARTILHADO do status do chip (singleton de modulo).
 *
 * Banner global + badge da sidebar consomem o mesmo snapshot: 1 request a cada
 * 20s pro app inteiro, em vez de 1 por componente. Nasceu do incidente
 * 2026-07-06: o chip ficou 1,5 dia caido e a unica pista era um badge
 * minusculo — agora o estado do chip e um cidadao de primeira classe da UI.
 */
let snapshot: ChipStatus | null = null;
let erroRede: string | null = null;
let subscribers = new Set<() => void>();
let timer: number | null = null;

async function poll() {
  try {
    snapshot = await api.whatsappStatus();
    erroRede = null;
  } catch (e) {
    erroRede = (e as Error).message;
  }
  subscribers.forEach((fn) => fn());
}

/**
 * Empurra um status recém-buscado pro snapshot compartilhado e notifica todos.
 *
 * Usado pela tela de Conexão: o poll local dela detecta a reconexão em ~3s, mas
 * o poller global só refresca a cada 20s. Sem isto, `conectado` (lido do
 * snapshot global) ficava até 20s desatualizado após parear, escondendo o
 * "WhatsApp conectado!" e reexibindo o formulário de reconexão sem necessidade.
 */
export function setChipSnapshot(s: ChipStatus): void {
  snapshot = s;
  erroRede = null;
  subscribers.forEach((fn) => fn());
}

function ensurePolling() {
  if (timer === null) {
    void poll();
    timer = window.setInterval(poll, POLL_MS);
  }
}

function stopIfIdle() {
  if (subscribers.size === 0 && timer !== null) {
    window.clearInterval(timer);
    timer = null;
  }
}

export function useChipStatus(): { status: ChipStatus | null; erroRede: string | null } {
  const [, force] = useState(0);

  useEffect(() => {
    const bump = () => force((n) => n + 1);
    subscribers.add(bump);
    ensurePolling();
    return () => {
      subscribers.delete(bump);
      stopIfIdle();
    };
  }, []);

  return { status: snapshot, erroRede };
}

/** Minutos desde que o chip caiu (null = online ou sem info). */
export function minutosOffline(status: ChipStatus | null): number | null {
  if (!status || !status.offline_desde) return null;
  const inicio = new Date(status.offline_desde).getTime();
  if (Number.isNaN(inicio)) return null;
  return Math.max(0, Math.round((Date.now() - inicio) / 60_000));
}
