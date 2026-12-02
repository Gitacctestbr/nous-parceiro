import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Plus, RotateCcw, UserCheck } from "lucide-react";
import { api } from "@/lib/api";
import { MAX_DIGITOS, formatarNumeroDisplay, soDigitos } from "@/lib/formato";
import type { Closer } from "@/types/closer";

interface Props {
  selecionado: Closer | null;
  onSelecionar: (c: Closer | null) => void;
}

export function CloserPicker({ selecionado, onSelecionar }: Props) {
  const [busca, setBusca] = useState("");
  const [resultados, setResultados] = useState<Closer[]>([]);
  const [buscando, setBuscando] = useState(false);
  const [erroBusca, setErroBusca] = useState<string | null>(null);
  const [tentativaBusca, setTentativaBusca] = useState(0);
  const [aberto, setAberto] = useState(false);
  const [criando, setCriando] = useState(false);
  const [novoNome, setNovoNome] = useState("");
  // Estado guarda SÓ dígitos (máx 13): exibição e valor salvo nunca divergem.
  const [novoNumero, setNovoNumero] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [salvando, setSalvando] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);

  // Busca de closers (debounce 200ms). Erro de rede NUNCA vira lista vazia
  // silenciosa: mostra estado de erro com ação de tentar de novo.
  useEffect(() => {
    if (selecionado) return;
    let cancel = false;
    setBuscando(true);
    const t = window.setTimeout(() => {
      api
        .listarClosers(busca)
        .then((cs) => {
          if (cancel) return;
          setResultados(cs);
          setErroBusca(null);
        })
        .catch((e) => {
          if (cancel) return;
          setErroBusca(e instanceof Error ? e.message : String(e));
        })
        .finally(() => {
          if (!cancel) setBuscando(false);
        });
    }, 200);
    return () => {
      cancel = true;
      window.clearTimeout(t);
    };
  }, [busca, selecionado, tentativaBusca]);

  useEffect(() => {
    function onClick(e: MouseEvent) {
      if (!ref.current?.contains(e.target as Node)) {
        setAberto(false);
        setCriando(false);
      }
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  function selecionar(c: Closer) {
    onSelecionar(c);
    setAberto(false);
    setBusca("");
  }

  function remover() {
    onSelecionar(null);
    setBusca("");
    setAberto(true);
  }

  function abrirCriar() {
    setCriando(true);
    const termo = busca.trim();
    const digitos = soDigitos(termo);
    if (digitos.length >= 4) {
      setNovoNumero(digitos.slice(0, MAX_DIGITOS));
      setNovoNome("");
    } else {
      setNovoNome(termo);
      setNovoNumero("");
    }
    setErro(null);
  }

  function cancelarCriar() {
    setCriando(false);
    setNovoNome("");
    setNovoNumero("");
    setErro(null);
  }

  async function salvarNovo() {
    setErro(null);
    if (!novoNome.trim()) {
      setErro("Nome do closer é obrigatório.");
      return;
    }
    if (soDigitos(novoNumero).length < 10) {
      setErro("Número inválido (mínimo 10 dígitos com DDD).");
      return;
    }
    setSalvando(true);
    try {
      const c = await api.criarCloser({
        nome: novoNome.trim(),
        numero_whatsapp: soDigitos(novoNumero),
      });
      onSelecionar(c);
      setAberto(false);
      setCriando(false);
      setBusca("");
      setNovoNome("");
      setNovoNumero("");
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setSalvando(false);
    }
  }

  if (selecionado) {
    return (
      <div
        className="mt-1 flex items-center gap-3 border px-3 py-2"
        style={{
          borderColor: "var(--border-1)",
          background: "var(--glass-2)",
          borderRadius: "var(--r-ctl)",
        }}
      >
        <UserCheck
          size={16}
          strokeWidth={1.75}
          className="shrink-0"
          style={{ color: "var(--ink-3)" }}
          aria-hidden
        />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm" style={{ color: "var(--text-1)" }}>
            {selecionado.nome}
          </div>
          <div className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
            {formatarNumeroDisplay(selecionado.numero_whatsapp)}
          </div>
        </div>
        <button type="button" onClick={remover} className="btn-ghost px-2 py-1 text-xs">
          trocar
        </button>
      </div>
    );
  }

  return (
    <div ref={ref} className="relative">
      <input
        type="text"
        className="input mt-1"
        placeholder="Digite o nome ou número do closer"
        value={busca}
        onChange={(e) => {
          setBusca(e.target.value);
          setAberto(true);
        }}
        onFocus={() => setAberto(true)}
        autoComplete="off"
      />
      {aberto && !criando && (
        <div
          className="absolute z-20 mt-1 w-full overflow-hidden border"
          style={{
            background: "var(--bg-1)",
            borderColor: "var(--border-1)",
            borderRadius: "var(--r-ctl)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="max-h-64 overflow-y-auto">
            {buscando && (
              <div
                className="flex items-center gap-2 px-3 py-2 text-sm"
                style={{ color: "var(--text-3)" }}
              >
                <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />
                buscando closers...
              </div>
            )}
            {!buscando && erroBusca && (
              <div
                className="m-2 border p-3"
                style={{
                  borderColor: "var(--danger-line)",
                  background: "var(--danger-bg)",
                  borderRadius: "var(--r-ctl)",
                }}
              >
                <div
                  className="flex items-start gap-2 text-sm"
                  style={{ color: "var(--danger-soft)" }}
                >
                  <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
                  <span>A busca de closers falhou. Tente de novo.</span>
                </div>
                <button
                  type="button"
                  onClick={() => setTentativaBusca((n) => n + 1)}
                  className="btn-ghost mt-2 px-2 py-1 text-xs"
                >
                  <RotateCcw size={14} strokeWidth={1.75} aria-hidden />
                  tentar de novo
                </button>
              </div>
            )}
            {!buscando && !erroBusca && resultados.length > 0 && (
              <ul className="divide-y divide-ink-800">
                {resultados.map((c) => (
                  <li key={c.id}>
                    <button
                      type="button"
                      onClick={() => selecionar(c)}
                      className="w-full px-3 py-2 text-left transition duration-150 hover:bg-ink-800 focus-visible:bg-ink-800 focus-visible:outline-none"
                    >
                      <div className="text-sm" style={{ color: "var(--text-1)" }}>
                        {c.nome}
                      </div>
                      <div className="num font-mono text-xs" style={{ color: "var(--text-3)" }}>
                        {formatarNumeroDisplay(c.numero_whatsapp)}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {!buscando && !erroBusca && resultados.length === 0 && (
              <div className="px-3 py-2 text-sm" style={{ color: "var(--text-3)" }}>
                {busca.trim()
                  ? `Nenhum closer encontrado pra "${busca.trim()}". Crie um novo abaixo.`
                  : "Nenhum closer cadastrado ainda. Crie o primeiro abaixo."}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={abrirCriar}
            className="flex w-full items-center gap-2 border-t border-ink-700 px-3 py-2 text-left text-sm font-medium text-accent transition duration-150 hover:bg-accent/10 focus-visible:bg-accent/10 focus-visible:outline-none"
          >
            <Plus size={16} strokeWidth={1.75} aria-hidden />
            Criar novo closer{busca.trim() && ` ("${busca.trim()}")`}
          </button>
        </div>
      )}
      {criando && (
        <div
          className="absolute z-20 mt-1 w-full space-y-2 border p-3"
          style={{
            background: "var(--bg-1)",
            borderColor: "var(--border-2)",
            borderRadius: "var(--r-ctl)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="label-tech">novo closer</div>
          <div className="hr-glow" aria-hidden />
          <input
            className="input"
            placeholder="Nome do closer"
            value={novoNome}
            onChange={(e) => setNovoNome(e.target.value)}
            maxLength={120}
            autoFocus
          />
          <input
            className="input font-mono"
            placeholder="+55 (11) 99999-9999"
            value={formatarNumeroDisplay(novoNumero)}
            onChange={(e) => setNovoNumero(soDigitos(e.target.value).slice(0, MAX_DIGITOS))}
            autoComplete="off"
            inputMode="tel"
          />
          {erro && (
            <div
              className="flex items-start gap-2 border px-3 py-2 text-xs"
              style={{
                borderColor: "var(--danger-line)",
                background: "var(--danger-bg)",
                borderRadius: "var(--r-ctl)",
                color: "var(--danger-soft)",
              }}
            >
              <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
              <span>{erro}</span>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={cancelarCriar}
              className="btn-ghost text-xs"
              disabled={salvando}
            >
              Cancelar
            </button>
            <button
              type="button"
              onClick={salvarNovo}
              disabled={salvando}
              className="btn-primary text-xs"
            >
              {salvando && (
                <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />
              )}
              {salvando ? "Salvando..." : "Criar"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
