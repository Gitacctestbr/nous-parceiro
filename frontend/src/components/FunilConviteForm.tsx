import { useEffect, useRef, useState } from "react";
import { Check, Loader2, TriangleAlert } from "lucide-react";
import { useTextInsertion } from "@/hooks/useTextInsertion";
import { api } from "@/lib/api";
import { PLACEHOLDERS_CONVITE, type FunilConfig } from "@/types/funilConfig";

/**
 * Editor da mensagem de convite de um funil. Serve pra editar um funil que ja
 * existe (`initial`) e pra criar um funil novo (sem `initial`: pede o nome).
 */
type EstadoSalvamento = "idle" | "salvando" | "salvo" | "erro";

export function FunilConviteForm({
  initial,
  onSaved,
  onCancel,
}: {
  initial?: FunilConfig;
  onSaved: (cfg: FunilConfig) => void;
  onCancel: () => void;
}) {
  const novo = !initial;
  const [nome, setNome] = useState("");
  const [texto, setTexto] = useState(initial?.mensagem_convite_template ?? "");
  const [salvamento, setSalvamento] = useState<EstadoSalvamento>("idle");
  const [erro, setErro] = useState<string | null>(null);
  const timeoutRef = useRef<number | null>(null);

  const { textareaRef, insertAt: inserir } = useTextInsertion(setTexto);

  useEffect(() => {
    return () => {
      if (timeoutRef.current !== null) window.clearTimeout(timeoutRef.current);
    };
  }, []);

  const preview = texto
    .replace(/{nome}/g, "João")
    .replace(/{nome_completo}/g, "João Silva")
    .replace(/{data_call}/g, "23/05")
    .replace(/{hora_call}/g, "14h00")
    .replace(/{link_convite}/g, "https://chat.whatsapp.com/EXEMPLO123")
    .replace(/{funil}/g, initial?.nome ?? (nome.trim() || "nome do funil"))
    .replace(/{contexto}/g, "(contexto da call aqui)");

  async function handleSalvar() {
    if (novo && !nome.trim()) {
      setErro("Dê um nome pro funil.");
      setSalvamento("erro");
      return;
    }
    if (!novo && !texto.trim() && (initial.mensagem_convite_template ?? "").trim()) {
      const ok = window.confirm(
        "Salvar sem texto apaga a mensagem de convite deste funil, e sem ela não dá pra cadastrar call nova nele. Apagar mesmo assim?",
      );
      if (!ok) return;
    }
    setSalvamento("salvando");
    setErro(null);
    try {
      const cfg = novo
        ? await api.criarFunil({
            nome: nome.trim(),
            mensagem_convite_template: texto.trim() || null,
          })
        : await api.atualizarFunilConfig(initial.funil, {
            mensagem_convite_template: texto.trim() || null,
          });
      setSalvamento("salvo");
      timeoutRef.current = window.setTimeout(() => onSaved(cfg), 700);
    } catch (e) {
      setErro((e as Error).message);
      setSalvamento("erro");
    }
  }

  return (
    <div className="space-y-6">
      {novo && (
        <div>
          <div className="label-tech">01 · Nome do funil</div>
          <div className="hr-glow mb-3 mt-1.5" aria-hidden />
          <input
            className="input"
            placeholder="Ex: Eventos, Parcerias, Lista fria"
            value={nome}
            maxLength={60}
            autoFocus
            onChange={(e) => setNome(e.target.value)}
            aria-label="Nome do funil"
          />
          <p className="mt-1.5 text-xs" style={{ color: "var(--text-3)" }}>
            É o nome que aparece na hora de cadastrar a call.
          </p>
        </div>
      )}
      <div>
        <div className="label-tech">{novo ? "02" : "01"} · Mensagem de convite</div>
        <div className="hr-glow mb-3 mt-1.5" aria-hidden />
        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          <span className="label">campos automáticos</span>
          {PLACEHOLDERS_CONVITE.map((ph) => (
            <button
              key={ph}
              type="button"
              onClick={() => inserir(ph)}
              title={`Inserir ${ph} na posição do cursor`}
              className="rounded-full border border-ink-700 bg-ink-800 px-2.5 py-1 font-mono text-xs text-ink-200 transition duration-150 hover:border-accent hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 active:translate-y-px"
            >
              {ph}
            </button>
          ))}
        </div>
        <textarea
          ref={textareaRef}
          className="input min-h-[160px] resize-y font-mono text-xs leading-relaxed"
          placeholder="Texto enviado no chat individual do lead. Posicione o cursor onde quer e clique nos campos automáticos acima."
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
        />
        <p className="mt-1.5 text-xs" style={{ color: "var(--text-3)" }}>
          Vai no privado do lead quando o Nous não consegue colocar ele direto no grupo. Sem
          essa mensagem, não dá pra cadastrar call neste funil.
        </p>
      </div>

      {texto && (
        <div>
          <div className="label-tech">{novo ? "03" : "02"} · Prévia com dados de exemplo</div>
          <div className="hr-glow mb-3 mt-1.5" aria-hidden />
          <div
            className="whitespace-pre-wrap border p-4 text-sm leading-relaxed"
            style={{
              borderRadius: "var(--r-ctl)",
              background: "var(--bg-2)",
              borderColor: "var(--border-1)",
              color: "var(--text-1)",
            }}
          >
            {preview}
          </div>
        </div>
      )}

      {salvamento === "erro" && erro && (
        <div
          className="flex items-start gap-2 border px-3 py-2.5 text-sm"
          style={{
            borderRadius: "var(--r-card-sm)",
            background: "var(--danger-bg)",
            borderColor: "var(--danger-line)",
            color: "var(--danger-soft)",
          }}
        >
          <TriangleAlert size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span>Não foi possível salvar: {erro}</span>
        </div>
      )}

      <div
        className="flex items-center justify-end gap-2 border-t pt-4"
        style={{ borderColor: "var(--border-1)" }}
      >
        <button type="button" onClick={onCancel} className="btn-ghost">
          Cancelar
        </button>
        <button
          type="button"
          onClick={handleSalvar}
          className="btn-primary"
          disabled={salvamento === "salvando" || salvamento === "salvo"}
        >
          {salvamento === "salvando" ? (
            <>
              <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
              Salvando...
            </>
          ) : salvamento === "salvo" ? (
            <>
              <Check size={16} strokeWidth={1.75} aria-hidden />
              Salvo
            </>
          ) : novo ? (
            "Criar funil e seguir pras macros"
          ) : (
            "Salvar"
          )}
        </button>
      </div>
    </div>
  );
}
