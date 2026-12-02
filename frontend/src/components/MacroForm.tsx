import { useState, type FormEvent } from "react";
import { AlertTriangle, ChevronRight, Link2, Loader2 } from "lucide-react";
import { useTextInsertion } from "@/hooks/useTextInsertion";
import { FASES, type Fase, type Funil, type Macro, type MacroPayload } from "@/types/macro";
import { rotuloFunil, useFunis } from "@/lib/funis";

interface Props {
  initial?: Macro;
  onSubmit: (payload: MacroPayload) => Promise<void>;
  onCancel: () => void;
  funilLock?: Funil;
}

const PLACEHOLDERS = ["{nome_lead}", "{data_call}", "{hora_call}", "{contexto}", "{funil}"];
const PLACEHOLDER_LINK = "{link_call}";

export function MacroForm({ initial, onSubmit, onCancel, funilLock }: Props) {
  const funis = useFunis();
  const [titulo, setTitulo] = useState(initial?.titulo ?? "");
  const [template, setTemplate] = useState(initial?.template ?? "");
  const [funil, setFunil] = useState<Funil>(initial?.funil ?? funilLock ?? "outbound");
  const [funilTextoLivre, setFunilTextoLivre] = useState(initial?.funil_texto_livre ?? "");
  const [fase, setFase] = useState<Fase>(initial?.fase ?? "aquecimento");
  const [janelaMin, setJanelaMin] = useState<string>(
    initial?.janela_min_dias?.toString() ?? "",
  );
  const [janelaMax, setJanelaMax] = useState<string>(
    initial?.janela_max_dias?.toString() ?? "",
  );
  const [offsetHoras, setOffsetHoras] = useState<string>(
    initial?.offset_horas_antes_call?.toString() ?? "",
  );
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  const exigeTextoLivre = funil === "mkt" || funil === "outro";

  const usaLinkCall = template.includes(PLACEHOLDER_LINK);

  const preview = template
    .replace(/{nome_lead}/g, "João")
    .replace(/{data_call}/g, "23/05")
    .replace(/{hora_call}/g, "14h00")
    .replace(/{contexto}/g, "(contexto da call aqui)")
    .replace(/{funil}/g, rotuloFunil(funil))
    .replace(/{link_call}/g, "https://meet.google.com/abc-defg-hij");

  const { textareaRef, insertAt: inserirPlaceholder } = useTextInsertion(setTemplate);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErro(null);
    if (exigeTextoLivre && !funilTextoLivre.trim()) {
      setErro("Texto livre é obrigatório quando o funil é MKT ou Outro");
      return;
    }
    setEnviando(true);
    try {
      await onSubmit({
        titulo: titulo.trim(),
        template: template.trim(),
        funil,
        funil_texto_livre: exigeTextoLivre ? funilTextoLivre.trim() : null,
        fase,
        janela_min_dias: janelaMin ? Number(janelaMin) : null,
        janela_max_dias: janelaMax ? Number(janelaMax) : null,
        offset_horas_antes_call: offsetHoras ? Number(offsetHoras) : null,
      });
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div>
        <div className="label-tech">01 · Identificação</div>
        <div className="hr-glow mb-4 mt-1.5" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <label className="label">Título interno</label>
            <input
              className="input mt-1"
              placeholder="ex: Lembrete véspera"
              value={titulo}
              onChange={(e) => setTitulo(e.target.value)}
              required
              maxLength={120}
            />
          </div>

          <div>
            <label className="label">Funil</label>
            <select
              className="input mt-1"
              value={funil}
              onChange={(e) => setFunil(e.target.value as Funil)}
              disabled={!!funilLock || !!initial}
            >
              {funis.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </select>
            {initial && (
              <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                Funil não pode ser alterado depois de criada
              </div>
            )}
          </div>

          <div>
            <label className="label">Fase</label>
            <select
              className="input mt-1"
              value={fase}
              onChange={(e) => setFase(e.target.value as Fase)}
            >
              {FASES.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </select>
            <div className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
              {FASES.find((f) => f.value === fase)?.descricao}
            </div>
          </div>

          {exigeTextoLivre && (
            <div className="sm:col-span-2">
              <label className="label">Origem (texto livre)</label>
              <input
                className="input mt-1"
                placeholder={
                  funil === "mkt" ? "ex: Anúncio Meta, novembro" : "ex: parceria com X"
                }
                value={funilTextoLivre}
                onChange={(e) => setFunilTextoLivre(e.target.value)}
                maxLength={200}
              />
            </div>
          )}
        </div>
      </div>

      <div>
        <div className="label-tech">02 · Mensagem</div>
        <div className="hr-glow mb-4 mt-1.5" />
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <label className="label">Texto enviado ao lead</label>
          <div className="flex flex-wrap items-center justify-end gap-1">
            {PLACEHOLDERS.map((ph) => (
              <button
                key={ph}
                type="button"
                onClick={() => inserirPlaceholder(ph)}
                className="rounded-full border border-ink-700 bg-ink-800 px-2.5 py-1 font-mono text-xs text-ink-200 transition duration-150 hover:border-accent hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 active:translate-y-px"
              >
                {ph}
              </button>
            ))}
            <button
              type="button"
              onClick={() => inserirPlaceholder(PLACEHOLDER_LINK)}
              // Destaque inconfundível por regra de produto (risco financeiro):
              // pill âmbar com borda forte, nunca some no meio dos placeholders neutros.
              className="inline-flex items-center gap-1.5 rounded-full border-[1.5px] px-3 py-1 font-mono text-xs font-semibold transition duration-150 hover:-translate-y-px hover:brightness-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-warning/60 active:translate-y-px"
              style={{
                background: "var(--warn-bg)",
                borderColor: "var(--warn)",
                color: "var(--warn-soft)",
              }}
              title="Cola o link da call (Meet/Zoom) aqui no texto"
            >
              <Link2 size={14} strokeWidth={1.75} aria-hidden />
              Inserir {PLACEHOLDER_LINK}
            </button>
          </div>
        </div>
        <textarea
          ref={textareaRef}
          className="input mt-1 min-h-[140px] resize-y font-mono text-xs leading-relaxed"
          placeholder="Texto que será enviado. Posicione o cursor onde quer e clique nos botões acima."
          value={template}
          onChange={(e) => setTemplate(e.target.value)}
          required
        />
        {usaLinkCall && (
          <div
            className="mt-2 flex items-start gap-2 border px-3.5 py-2.5 text-xs font-medium"
            style={{
              borderColor: "var(--warn-line)",
              borderLeft: "3px solid var(--warn)",
              background: "var(--warn-bg)",
              borderRadius: "var(--r-ctl)",
              color: "var(--warn-soft)",
            }}
            role="note"
          >
            <AlertTriangle size={14} strokeWidth={2} className="mt-0.5 shrink-0" aria-hidden />
            <span>
              Esta macro precisa que a call tenha link cadastrado. Sem o link, o cadastro da call
              neste funil é bloqueado e o disparo não acontece.
            </span>
          </div>
        )}

        {template && (
          <div className="card mt-4 p-5">
            <div className="label mb-2">Prévia com dados de exemplo</div>
            <div
              className="whitespace-pre-wrap border p-3 text-sm"
              style={{
                background: "var(--bg-2)",
                borderColor: "var(--border-1)",
                borderRadius: "var(--r-ctl)",
                color: "var(--text-1)",
              }}
            >
              {preview}
            </div>
          </div>
        )}
      </div>

      <details className="group">
        <summary className="flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">
          <ChevronRight
            size={14}
            strokeWidth={1.75}
            aria-hidden
            className="shrink-0 transition duration-150 group-open:rotate-90"
            style={{ color: "var(--text-3)" }}
          />
          <span className="label-tech">03 · Horário avançado</span>
          <span className="label-tech">(opcional)</span>
        </summary>
        <div className="hr-glow mb-4 mt-1.5" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="label">Janela mín. (dias até a call)</label>
            <input
              type="number"
              min={0}
              className="input mt-1 font-mono"
              placeholder="ex: 5"
              value={janelaMin}
              onChange={(e) => setJanelaMin(e.target.value)}
            />
          </div>
          <div>
            <label className="label">Janela máx. (dias até a call)</label>
            <input
              type="number"
              min={0}
              className="input mt-1 font-mono"
              placeholder="ex: 10"
              value={janelaMax}
              onChange={(e) => setJanelaMax(e.target.value)}
            />
          </div>
          <div>
            <label className="label">Disparar X horas antes da call</label>
            <input
              type="number"
              min={0}
              className="input mt-1 font-mono"
              placeholder="ex: 2"
              value={offsetHoras}
              onChange={(e) => setOffsetHoras(e.target.value)}
            />
          </div>
        </div>
      </details>

      {erro && (
        <div
          className="flex items-start gap-2 border px-3 py-2 text-sm"
          style={{
            borderColor: "var(--danger-line)",
            background: "var(--danger-bg)",
            borderRadius: "var(--r-ctl)",
            color: "var(--danger-soft)",
          }}
          role="alert"
        >
          <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1">{erro}</span>
        </div>
      )}

      <div className="flex justify-end gap-2 border-t pt-4" style={{ borderColor: "var(--border-1)" }}>
        <button type="button" onClick={onCancel} className="btn-ghost" disabled={enviando}>
          Cancelar
        </button>
        <button type="submit" className="btn-primary" disabled={enviando}>
          {enviando ? (
            <>
              <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
              Salvando...
            </>
          ) : initial ? (
            "Salvar alterações"
          ) : (
            "Criar macro"
          )}
        </button>
      </div>
    </form>
  );
}
