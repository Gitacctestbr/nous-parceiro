import { useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { Info, Loader2 } from "lucide-react";
import { Modal } from "@/components/Modal";
import { api, ApiError } from "@/lib/api";
import { isoParaDatetimeLocal } from "@/lib/formato";
import type { MacroAgendada } from "@/types/call";

interface Props {
  open: boolean;
  onClose: () => void;
  callId: string;
  macro: MacroAgendada | null;
  onSalvo: () => void;
}

/**
 * Edita horário e/ou texto de UMA macro pendente desta call
 * (PATCH /api/calls/{id}/macros-agendadas/{mid}). O texto editado vale só
 * pra esta call; o catálogo do funil não muda.
 *
 * O erro do servidor aparece DENTRO do modal (antes ia pro banner do topo da
 * página, fora da vista, e parecia que salvar não fazia nada).
 * Portal no <body> pelo mesmo motivo do EditarLeadModal: card com
 * backdrop-filter prende `position: fixed`.
 */
export function EditarMacroModal({ open, onClose, callId, macro, onSalvo }: Props) {
  const [horario, setHorario] = useState("");
  const [texto, setTexto] = useState("");
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  // Só reinicia ao abrir ou trocar de macro: o polling da lista não pode
  // apagar o que está sendo digitado.
  useEffect(() => {
    if (open && macro) {
      setHorario(isoParaDatetimeLocal(macro.previsto_para));
      setTexto(macro.texto_renderizado ?? "");
      setErro(null);
    }
  }, [open, macro]);

  if (!macro) return null;

  async function salvar(e: FormEvent) {
    e.preventDefault();
    e.stopPropagation();
    if (!macro) return;

    const quando = new Date(horario);
    if (!horario.trim() || Number.isNaN(quando.getTime())) {
      setErro("Horário incompleto. Preencha dia, mês, ano, hora e minuto antes de salvar.");
      return;
    }
    const textoLimpo = texto.trim();
    if (!textoLimpo) {
      setErro("O texto não pode ficar vazio.");
      return;
    }

    const patch: { previsto_para?: string; texto_renderizado?: string } = {};
    if (horario !== isoParaDatetimeLocal(macro.previsto_para)) patch.previsto_para = quando.toISOString();
    if (textoLimpo !== (macro.texto_renderizado ?? "").trim()) patch.texto_renderizado = textoLimpo;
    if (!patch.previsto_para && !patch.texto_renderizado) {
      onClose();
      return;
    }

    setSalvando(true);
    setErro(null);
    try {
      await api.editarMacroAgendada(callId, macro.id, patch);
      onSalvo();
      onClose();
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Não consegui salvar. Tente de novo.");
    } finally {
      setSalvando(false);
    }
  }

  return createPortal(
    <Modal open={open} onClose={onClose} title={`Editar ${macro.titulo}`} size="lg" travarOverlay>
      <form onSubmit={salvar} className="space-y-4">
        <div
          className="flex items-start gap-2 p-3 text-xs"
          style={{ background: "var(--glass-2)", borderRadius: "var(--r-chip)", color: "var(--text-2)" }}
        >
          <Info size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            A reunião mudou de horário? Use <b>editar call</b> e troque a data e hora: ele reprograma todas
            as macros e reescreve o horário nos textos de uma vez. Aqui é pra ajustar só esta mensagem.
          </span>
        </div>

        <div>
          <label className="label" htmlFor="em-horario">Horário de envio</label>
          <input
            id="em-horario"
            type="datetime-local"
            className="input mt-1 w-56 font-mono"
            value={horario}
            onChange={(e) => setHorario(e.target.value)}
            required
          />
        </div>

        <div>
          <label className="label" htmlFor="em-texto">Texto que vai sair pro lead</label>
          <textarea
            id="em-texto"
            className="input mt-1 min-h-[220px] text-sm"
            value={texto}
            onChange={(e) => setTexto(e.target.value)}
            maxLength={4096}
            required
          />
          <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
            Vale só pra esta call. O texto vai exatamente como está aqui, sem {"{placeholders}"}.
          </div>
        </div>

        {erro && (
          <div role="alert" className="text-sm" style={{ color: "var(--danger-soft)" }}>
            {erro}
            {/DEPOIS da call/i.test(erro) && (
              <div className="mt-2">
                Se a reunião mudou de horário,{" "}
                <Link to={`/calls/${callId}/editar`} className="underline" onClick={onClose}>
                  abra editar call
                </Link>{" "}
                e troque a data e hora da call primeiro.
              </div>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <button type="button" className="btn-ghost text-sm" onClick={onClose}>
            Cancelar
          </button>
          <button type="submit" className="btn-primary text-sm" disabled={salvando}>
            {salvando && <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />}
            Salvar
          </button>
        </div>
      </form>
    </Modal>,
    document.body,
  );
}
