import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { CalendarPlus, Loader2 } from "lucide-react";
import type { Call } from "@/types/call";

/** Estados que já saíram da agenda (não aparecem na timeline). */
const FORA_DA_AGENDA = new Set(["cancelada", "call_realizada", "no_show"]);
const DIAS = 7;
/** Quanto de eixo uma pill "ocupa" pra decidir se desce de faixa (horas). */
const OCUPACAO_H = 2.5;
const ALTURA_FAIXA = 34;

interface Pill {
  call: Call;
  hora: number; // hora decimal local
  faixa: number;
}

interface Linha {
  dia: Date;
  rotulo: string;
  ehHoje: boolean;
  pills: Pill[];
  faixas: number;
}

function inicioDoDia(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

function rotuloDia(d: Date, i: number): string {
  if (i === 0) return "Hoje";
  if (i === 1) return "Amanhã";
  const sem = d.toLocaleDateString("pt-BR", { weekday: "short" }).replace(".", "");
  return `${sem.charAt(0).toUpperCase()}${sem.slice(1)} ${String(d.getDate()).padStart(2, "0")}`;
}

function horaDecimal(d: Date): number {
  return d.getHours() + d.getMinutes() / 60;
}

function primeiroNome(nome: string): string {
  const partes = nome.trim().split(/\s+/);
  return partes.length > 1 ? `${partes[0]} ${partes[1].charAt(0)}.` : partes[0] || "Lead";
}

/** Agenda dos próximos 7 dias em eixo de horas (gantt da referência). Só leitura. */
export function AgendaTimeline({
  calls,
  carregando,
  erro,
}: {
  calls: Call[] | null;
  carregando: boolean;
  erro: string | null;
}) {
  const [agora, setAgora] = useState(() => new Date());
  useEffect(() => {
    const t = window.setInterval(() => setAgora(new Date()), 15000);
    return () => window.clearInterval(t);
  }, []);

  const hojeKey = inicioDoDia(agora).getTime();

  const { linhas, horaIni, horaFim, total } = useMemo(() => {
    const hoje = new Date(hojeKey);
    const fim = new Date(hoje.getFullYear(), hoje.getMonth(), hoje.getDate() + DIAS);
    const validas = (calls ?? [])
      .filter((c) => !FORA_DA_AGENDA.has(c.estado))
      .map((c) => ({ call: c, quando: new Date(c.data_hora) }))
      .filter(({ quando }) => quando >= hoje && quando < fim)
      .sort((a, b) => a.quando.getTime() - b.quando.getTime());

    let ini = 8;
    let fimH = 20;
    for (const { quando } of validas) {
      const h = horaDecimal(quando);
      ini = Math.min(ini, Math.floor(h));
      fimH = Math.max(fimH, Math.ceil(h + OCUPACAO_H));
    }
    fimH = Math.min(24, fimH);

    const ls: Linha[] = Array.from({ length: DIAS }, (_, i) => {
      const dia = new Date(hoje.getFullYear(), hoje.getMonth(), hoje.getDate() + i);
      return { dia, rotulo: rotuloDia(dia, i), ehHoje: i === 0, pills: [], faixas: 1 };
    });
    for (const { call, quando } of validas) {
      const i = Math.round((inicioDoDia(quando).getTime() - hoje.getTime()) / 86400000);
      const linha = ls[i];
      if (!linha) continue;
      const hora = horaDecimal(quando);
      // primeira faixa livre (sem pill ocupando esse trecho do eixo)
      let faixa = 0;
      while (
        linha.pills.some((p) => p.faixa === faixa && Math.abs(p.hora - hora) < OCUPACAO_H)
      ) {
        faixa += 1;
      }
      linha.pills.push({ call, hora, faixa });
      linha.faixas = Math.max(linha.faixas, faixa + 1);
    }
    return { linhas: ls, horaIni: ini, horaFim: fimH, total: validas.length };
  }, [calls, hojeKey]);

  const span = horaFim - horaIni;
  const posicao = (h: number) => `${((h - horaIni) / span) * 100}%`;
  const horas = Array.from({ length: span + 1 }, (_, i) => horaIni + i);
  const agoraH = horaDecimal(agora);
  const agoraVisivel = agoraH >= horaIni && agoraH <= horaFim;

  return (
    <div className="flex h-full min-w-0 flex-col">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <span className="label">Agenda</span>
          <h2 className="card-title mt-1">Próximos 7 dias</h2>
        </div>
        <span className="status-pill">
          <span className="live-dot live-dot-ink" aria-hidden />
          <span className="num">
            {total} {total === 1 ? "call marcada" : "calls marcadas"}
          </span>
        </span>
      </div>

      {calls === null && carregando ? (
        <div className="flex flex-1 items-center gap-2 py-10 text-sm" style={{ color: "var(--text-3)" }}>
          <Loader2 size={15} className="animate-spin" aria-hidden />
          Lendo a agenda
        </div>
      ) : calls === null && erro ? (
        <p className="py-10 text-sm" style={{ color: "var(--text-3)" }}>
          Não deu pra ler a agenda agora. Ela tenta de novo sozinha em 1 minuto.
        </p>
      ) : total === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 py-10 text-center fade-in">
          <span
            className="flex h-11 w-11 items-center justify-center rounded-full"
            style={{ background: "var(--glass-2)", color: "var(--text-2)" }}
            aria-hidden
          >
            <CalendarPlus size={18} strokeWidth={1.6} />
          </span>
          <p className="text-sm" style={{ color: "var(--text-2)" }}>
            Nenhuma call nos próximos 7 dias.
          </p>
          <Link to="/calls/nova" className="btn-ghost text-sm">
            Agendar call
          </Link>
        </div>
      ) : (
        <div className="no-scrollbar -mx-1 overflow-x-auto px-1 pb-1">
          <div className="relative min-w-[680px]">
            {linhas.map((l, idx) => (
              <div key={l.dia.getTime()} className="flex items-stretch">
                <div
                  className="sticky left-0 z-[2] flex w-[84px] flex-none items-center pr-3 text-[12.5px]"
                  style={{
                    background: "var(--card)",
                    color: l.ehHoje ? "var(--text-1)" : "var(--text-2)",
                    fontWeight: l.ehHoje ? 600 : 400,
                  }}
                >
                  {l.rotulo}
                </div>
                <div
                  className="relative flex-1"
                  style={{ height: l.faixas * ALTURA_FAIXA + 8 }}
                >
                  {l.pills.map((p, j) => {
                    const quando = new Date(p.call.data_hora);
                    const hhmm = quando.toLocaleTimeString("pt-BR", {
                      hour: "2-digit",
                      minute: "2-digit",
                    });
                    return (
                      <Link
                        key={p.call.id}
                        to={`/calls/${p.call.id}`}
                        title={`${p.call.lead.nome}, ${hhmm}${p.call.closer ? ` com ${p.call.closer.nome}` : ""}`}
                        className="reveal lift absolute z-[1] flex h-[28px] max-w-[150px] items-center gap-1.5 rounded-full px-3 text-[12px] no-underline"
                        style={
                          {
                            left: posicao(p.hora),
                            top: 4 + p.faixa * ALTURA_FAIXA,
                            background: "var(--ink)",
                            color: "var(--on-ink)",
                            "--i": idx + j,
                          } as CSSProperties
                        }
                      >
                        <span className="num flex-none" style={{ color: "var(--on-ink-3)" }}>
                          {hhmm}
                        </span>
                        <span className="truncate font-medium">{primeiroNome(p.call.lead.nome)}</span>
                      </Link>
                    );
                  })}
                </div>
              </div>
            ))}

            {/* grade pontilhada + eixo de horas */}
            <div className="pointer-events-none absolute inset-y-0 left-[84px] right-0" aria-hidden>
              {horas.map((h) => (
                <span
                  key={h}
                  className="absolute inset-y-0"
                  style={{ left: posicao(h), borderLeft: "1px dashed var(--grid-dash)" }}
                />
              ))}
              {agoraVisivel && (
                <span
                  className="absolute inset-y-0 z-[3]"
                  style={{
                    left: posicao(agoraH),
                    width: 1.5,
                    background: "var(--ink)",
                    transition: "left 1s linear",
                  }}
                >
                  <span
                    className="absolute -left-[3px] -top-[3px] h-2 w-2 rounded-full"
                    style={{ background: "var(--ink)" }}
                  />
                </span>
              )}
            </div>
            <div className="relative ml-[84px] mt-2 h-4 text-[11px]" style={{ color: "var(--text-3)" }}>
              {horas.map((h) => (
                <span
                  key={h}
                  className="num absolute -translate-x-1/2"
                  style={{ left: posicao(h) }}
                >
                  {h}h
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
