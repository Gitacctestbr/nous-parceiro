import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertTriangle, Check, History, Loader2, UserPlus } from "lucide-react";
import { CloserPicker } from "@/components/CloserPicker";
import { api, ApiError } from "@/lib/api";
import { formatarNumeroDisplay, paraInputDatetime, soDigitos } from "@/lib/formato";
import { type Funil } from "@/types/macro";
import { useFunis } from "@/lib/funis";
import type { Closer } from "@/types/closer";

type Resultado = "realizada_primeira" | "realizada_remarcacao" | "no_show";

const RESULTADOS: { value: Resultado; label: string; detalhe: string }[] = [
  {
    value: "realizada_primeira",
    label: "Realizada (compareceu de primeira)",
    detalhe: "O lead apareceu na call originalmente marcada.",
  },
  {
    value: "realizada_remarcacao",
    label: "Realizada (numa remarcação)",
    detalhe: "O lead faltou, foi recuperado e compareceu depois.",
  },
  {
    value: "no_show",
    label: "No-show (não compareceu)",
    detalhe: "O lead nunca apareceu.",
  },
];

/** Label numerada de seção (mesmo padrão da NewCallPage). */
function SecaoLabel({ numero, nome }: { numero: string; nome: string }) {
  return (
    <div>
      <div className="label-tech">
        {numero} · {nome}
      </div>
      <div className="hr-glow mb-4 mt-1.5" aria-hidden />
    </div>
  );
}

/**
 * Registro retroativo: call que JÁ aconteceu, só pra histórico e métricas.
 * Nada dispara (sem grupo, sem macros, sem cadência). Funcionalidade
 * opcional — o gestor usa se quiser completar o retrato do dashboard.
 */
export function RetroativaPage() {
  const funis = useFunis();
  const navigate = useNavigate();

  const ontem = new Date();
  ontem.setDate(ontem.getDate() - 1);
  ontem.setHours(10, 0, 0, 0);

  const [numero, setNumero] = useState("");
  const [nome, setNome] = useState("");
  const [leadEncontrado, setLeadEncontrado] = useState<"novo" | "existente" | "verificando" | null>(null);
  const [closer, setCloser] = useState<Closer | null>(null);
  const [dataHora, setDataHora] = useState<string>(paraInputDatetime(ontem));
  const [funil, setFunil] = useState<Funil>("outbound");
  const [funilTextoLivre, setFunilTextoLivre] = useState("");
  const [resultado, setResultado] = useState<Resultado | null>(null);
  const [contexto, setContexto] = useState("");
  const [observacao, setObservacao] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  const exigeTextoLivre = funil === "mkt" || funil === "outro";

  // Lookup do lead pelo número (mesmo comportamento da NewCallPage)
  const nomeVeioDoLead = useRef(false);
  function limparNomeAutomatico() {
    if (nomeVeioDoLead.current) {
      nomeVeioDoLead.current = false;
      setNome("");
    }
  }
  useEffect(() => {
    const d = soDigitos(numero);
    if (d.length < 10) {
      limparNomeAutomatico();
      setLeadEncontrado(null);
      return;
    }
    let cancelado = false;
    setLeadEncontrado("verificando");
    const timer = window.setTimeout(async () => {
      try {
        const lead = await api.leadPorNumero(d);
        if (cancelado) return;
        if (lead) {
          setNome(lead.nome);
          nomeVeioDoLead.current = true;
          setLeadEncontrado("existente");
        } else {
          limparNomeAutomatico();
          setLeadEncontrado("novo");
        }
      } catch {
        if (!cancelado) setLeadEncontrado(null);
      }
    }, 400);
    return () => {
      cancelado = true;
      window.clearTimeout(timer);
    };
  }, [numero]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErro(null);

    if (soDigitos(numero).length < 10) {
      setErro("Número de WhatsApp inválido (mínimo 10 dígitos com DDD).");
      return;
    }
    if (!nome.trim()) {
      setErro("Nome do lead é obrigatório.");
      return;
    }
    if (!dataHora || new Date(dataHora).getTime() >= Date.now()) {
      setErro("A data precisa estar no passado: registro retroativo é pra call que já aconteceu.");
      return;
    }
    if (exigeTextoLivre && !funilTextoLivre.trim()) {
      setErro(`Funil "${funil === "mkt" ? "MKT" : "Outro"}" exige preencher a origem.`);
      return;
    }
    if (!resultado) {
      setErro("Escolha o desfecho da call (realizada ou no-show).");
      return;
    }

    setEnviando(true);
    try {
      const call = await api.criarCallRetroativa({
        lead: { nome: nome.trim(), numero_whatsapp: soDigitos(numero) },
        closer_id: closer?.id ?? null,
        data_hora: new Date(dataHora).toISOString(),
        funil,
        funil_texto_livre: exigeTextoLivre ? funilTextoLivre.trim() : null,
        contexto: contexto.trim() || null,
        observacao: observacao.trim() || null,
        resultado,
      });
      navigate(`/calls/${call.id}`);
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : (err as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <>
      <header className="mb-8">
        <div className="label">
          <Link to="/dashboard" className="ghost-link">
            Dashboard
          </Link>{" "}
          / Registrar call passada
        </div>
        <h1 className="page-title mt-2 flex items-center gap-3">
          <span className="icon-btn pointer-events-none shrink-0" aria-hidden>
            <History size={18} strokeWidth={1.75} />
          </span>
          Registrar call passada
        </h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-2)" }}>
          Só pra histórico e métricas: nada é disparado, nenhum grupo é criado.
        </p>
      </header>

      <form onSubmit={handleSubmit} className="max-w-2xl space-y-6">
        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="01" nome="Lead" />
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="label" htmlFor="rt-numero">Número de WhatsApp</label>
              <input
                id="rt-numero"
                className="input mt-1"
                placeholder="+55 (11) 99999-9999"
                value={formatarNumeroDisplay(numero)}
                onChange={(e) => setNumero(soDigitos(e.target.value).slice(0, 13))}
                inputMode="tel"
              />
              {leadEncontrado === "existente" && (
                <div className="mt-1 flex items-center gap-1 text-xs" style={{ color: "var(--ok-soft)" }}>
                  <Check size={12} strokeWidth={1.75} aria-hidden />
                  lead já cadastrado, nome preenchido
                </div>
              )}
              {leadEncontrado === "novo" && (
                <div className="mt-1 flex items-center gap-1 text-xs" style={{ color: "var(--text-3)" }}>
                  <UserPlus size={12} strokeWidth={1.75} aria-hidden />
                  lead novo, será criado
                </div>
              )}
            </div>
            <div>
              <label className="label" htmlFor="rt-nome">Nome do lead</label>
              <input
                id="rt-nome"
                className="input mt-1"
                placeholder="Nome e sobrenome"
                value={nome}
                onChange={(e) => setNome(e.target.value)}
                disabled={leadEncontrado === "existente"}
                maxLength={120}
              />
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="02" nome="A call" />
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="label" htmlFor="rt-data">Quando aconteceu</label>
                <input
                  id="rt-data"
                  type="datetime-local"
                  className="input mt-1 font-mono"
                  value={dataHora}
                  max={paraInputDatetime(new Date())}
                  onChange={(e) => setDataHora(e.target.value)}
                />
              </div>
              <div>
                <label className="label" htmlFor="rt-funil">Funil de origem</label>
                <select
                  id="rt-funil"
                  className="input mt-1"
                  value={funil}
                  onChange={(e) => setFunil(e.target.value as Funil)}
                >
                  {funis.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {exigeTextoLivre && (
              <div>
                <label className="label" htmlFor="rt-origem">Origem (texto livre)</label>
                <input
                  id="rt-origem"
                  className="input mt-1"
                  placeholder="De onde veio esse lead?"
                  value={funilTextoLivre}
                  onChange={(e) => setFunilTextoLivre(e.target.value)}
                  maxLength={200}
                />
              </div>
            )}

            <div>
              <span className="label">Closer (opcional)</span>
              <div className="mt-1">
                <CloserPicker selecionado={closer} onSelecionar={setCloser} />
              </div>
            </div>
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="03" nome="Desfecho" />
          <div className="space-y-2">
            {RESULTADOS.map((r) => (
              <label
                key={r.value}
                className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition duration-150 ${
                  resultado === r.value
                    ? "border-[color:var(--ink)] bg-[color:var(--glass-2)]"
                    : "border-[color:var(--border-1)] hover:border-[color:var(--border-2)]"
                }`}
              >
                <input
                  type="radio"
                  name="resultado"
                  checked={resultado === r.value}
                  onChange={() => setResultado(r.value)}
                  className="mt-1 h-4 w-4 cursor-pointer"
                  style={{ accentColor: "var(--ink)" }}
                />
                <span>
                  <span className="block text-sm font-medium" style={{ color: "var(--text-1)" }}>{r.label}</span>
                  <span className="block text-xs" style={{ color: "var(--text-3)" }}>{r.detalhe}</span>
                </span>
              </label>
            ))}
          </div>
        </section>

        <section className="card p-5 sm:p-7">
          <SecaoLabel numero="04" nome="Notas (opcional)" />
          <div className="space-y-4">
            <div>
              <label className="label" htmlFor="rt-contexto">Contexto</label>
              <textarea
                id="rt-contexto"
                className="input mt-1 min-h-[70px]"
                placeholder="Sobre o que era a call (se quiser registrar)"
                value={contexto}
                onChange={(e) => setContexto(e.target.value)}
              />
            </div>
            <div>
              <label className="label" htmlFor="rt-obs">Observação</label>
              <textarea
                id="rt-obs"
                className="input mt-1 min-h-[50px]"
                value={observacao}
                onChange={(e) => setObservacao(e.target.value)}
              />
            </div>
          </div>
        </section>

        {erro && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-lg border p-4 text-sm"
            style={{ borderColor: "var(--danger-line)", background: "var(--danger-bg)", color: "var(--danger-soft)" }}
          >
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <span>{erro}</span>
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Link to="/dashboard" className="btn-ghost">
            Cancelar
          </Link>
          <button type="submit" className="btn-primary" disabled={enviando}>
            {enviando && <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />}
            {enviando ? "Salvando..." : "Registrar call"}
          </button>
        </div>
      </form>
    </>
  );
}
