import { useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Loader2 } from "lucide-react";
import { Modal } from "@/components/Modal";
import { api, ApiError } from "@/lib/api";
import { MAX_DIGITOS, formatarNumeroDisplay, soDigitos } from "@/lib/formato";
import type { Lead } from "@/types/call";

interface Props {
  open: boolean;
  onClose: () => void;
  lead: Pick<Lead, "id" | "nome" | "numero_whatsapp"> | null;
  onSalvo: (lead: Lead) => void;
}

/**
 * Corrige nome e/ou número de um lead já cadastrado (PATCH /api/leads/{id}).
 * Só manda pro servidor o campo que mudou. A regra de quando o número pode
 * mudar mora no backend; aqui só mostramos o motivo quando ele recusa.
 *
 * Renderiza em portal no <body>: os cards têm backdrop-filter, que prende um
 * `position: fixed` dentro do card (a janela abria apagada e espremida).
 * E o submit não pode subir: na Nova call este modal vive dentro do <form>
 * da call, e evento React atravessa portal. Sem o stopPropagation, salvar o
 * lead dispararia o cadastro da call.
 */
export function EditarLeadModal({ open, onClose, lead, onSalvo }: Props) {
  const [nome, setNome] = useState("");
  const [numero, setNumero] = useState("");
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => {
    if (open && lead) {
      setNome(lead.nome);
      setNumero(soDigitos(lead.numero_whatsapp));
      setErro(null);
    }
  }, [open, lead]);

  if (!lead) return null;

  const nomeLimpo = nome.trim();
  const mudouNome = nomeLimpo !== lead.nome;
  const mudouNumero = numero !== soDigitos(lead.numero_whatsapp);
  const podeSalvar = !salvando && nomeLimpo.length > 0 && numero.length >= 10 && (mudouNome || mudouNumero);

  async function salvar(e: FormEvent) {
    e.preventDefault();
    e.stopPropagation();
    if (!lead || !podeSalvar) return;
    setSalvando(true);
    setErro(null);
    try {
      const payload: { nome?: string; numero_whatsapp?: string } = {};
      if (mudouNome) payload.nome = nomeLimpo;
      if (mudouNumero) payload.numero_whatsapp = numero;
      const atualizado = await api.editarLead(lead.id, payload);
      onSalvo(atualizado);
      onClose();
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Não consegui salvar. Tente de novo.");
    } finally {
      setSalvando(false);
    }
  }

  return createPortal(
    <Modal open={open} onClose={onClose} title="Editar lead" size="md" travarOverlay>
      <form onSubmit={salvar} className="space-y-4">
        <div>
          <label className="label" htmlFor="el-nome">Nome do lead</label>
          <input
            id="el-nome"
            className="input mt-1"
            value={nome}
            onChange={(e) => setNome(e.target.value)}
            maxLength={120}
            autoFocus
            required
          />
        </div>
        <div>
          <label className="label" htmlFor="el-numero">Número de WhatsApp</label>
          <input
            id="el-numero"
            className="input mt-1 font-mono"
            value={formatarNumeroDisplay(numero)}
            onChange={(e) => setNumero(soDigitos(e.target.value).slice(0, MAX_DIGITOS))}
            inputMode="tel"
            autoComplete="off"
            required
          />
          <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
            Mensagens que ainda vão sair usam o nome novo. O nome do grupo no WhatsApp não muda sozinho.
          </div>
        </div>

        {erro && (
          <div role="alert" className="text-sm" style={{ color: "var(--danger-soft)" }}>
            {erro}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <button type="button" className="btn-ghost text-sm" onClick={onClose}>
            Cancelar
          </button>
          <button type="submit" className="btn-primary text-sm" disabled={!podeSalvar}>
            {salvando && <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />}
            Salvar
          </button>
        </div>
      </form>
    </Modal>,
    document.body,
  );
}
