import { useEffect, useMemo, useState } from "react";
import { Link2, ListChecks, Loader2, RefreshCw, Search, Users } from "lucide-react";
import { api } from "@/lib/api";
import type { GrupoDoChip, GruposDoChipResposta } from "@/types/metricas";

/** Escolha do grupo existente: pelo picker (jid) ou colando o link (plano B). */
export type GrupoEscolhido =
  | { tipo: "jid"; group_jid: string; nome: string }
  | { tipo: "link"; link: string };

interface Props {
  value: GrupoEscolhido | null;
  onChange: (v: GrupoEscolhido | null) => void;
  /** Avisa o pai quando a lista esta carregando (ex.: Modal trava o overlay). */
  onCarregandoChange?: (carregando: boolean) => void;
}

// Uma varredura em voo por vez pro app inteiro (padrao de hooks/useChipStatus.ts).
// Abrir, fechar e reabrir o picker reaproveita a chamada que ja esta rodando em
// vez de pedir outra lista de ~30 s ao WhatsApp. Sem cache de resultado aqui:
// o cache (10 min) mora no backend e "recarregar" fura os dois com forcar=1.
let emVoo: Promise<GruposDoChipResposta> | null = null;
let emVooDesde = 0;

function buscarGrupos(forcar: boolean): Promise<GruposDoChipResposta> {
  if (!forcar && emVoo) return emVoo;
  emVooDesde = Date.now();
  const p = api.whatsappGrupos(forcar).finally(() => {
    if (emVoo === p) emVoo = null;
  });
  emVoo = p;
  return p;
}

/** Iniciais pro avatar quando o grupo nao tem foto. */
function iniciais(nome: string): string {
  const partes = nome.trim().split(/\s+/).filter(Boolean);
  if (partes.length === 0) return "?";
  if (partes.length === 1) return partes[0].slice(0, 2).toUpperCase();
  return (partes[0][0] + partes[1][0]).toUpperCase();
}

/**
 * Picker de grupo existente: lista os grupos que o chip participa
 * (GET /api/whatsapp/grupos), com busca por nome e link de convite como
 * plano B. O chip precisa estar DENTRO do grupo pra gerenciar as macros:
 * se o grupo nao aparece na lista, o link resolve (o chip entra por ele).
 */
export default function GrupoPicker({ value, onChange, onCarregandoChange }: Props) {
  const [grupos, setGrupos] = useState<GrupoDoChip[]>([]);
  const [carregando, setCarregando] = useState(true);
  const [segundos, setSegundos] = useState(0);
  const [erro, setErro] = useState<string | null>(null);
  const [busca, setBusca] = useState("");
  const [modoLink, setModoLink] = useState(false);
  const [recarregarKey, setRecarregarKey] = useState(0);

  useEffect(() => {
    let vivo = true;
    setCarregando(true);
    setErro(null);
    buscarGrupos(recarregarKey > 0)
      .then((r) => {
        if (!vivo) return;
        if (r.erro) {
          setErro(r.erro);
          setModoLink(true); // plano B automatico
        } else {
          setGrupos(r.grupos);
        }
      })
      .catch(() => {
        if (!vivo) return;
        setErro("nao consegui falar com o servidor, use o link de convite");
        setModoLink(true);
      })
      .finally(() => {
        if (vivo) setCarregando(false);
      });
    return () => {
      vivo = false;
    };
  }, [recarregarKey]);

  // Fora das deps do fetch de proposito: callback inline no pai nao pode
  // disparar varredura nova. O cleanup avisa `false` no desmonte (modal
  // fechado no X durante o load), senao o pai ficaria com "carregando" preso.
  useEffect(() => {
    onCarregandoChange?.(carregando);
    return () => onCarregandoChange?.(false);
  }, [carregando, onCarregandoChange]);

  // Segundos desde o inicio da varredura (a compartilhada, se for o caso):
  // a espera de ~30 s precisa mostrar que a tela nao travou.
  useEffect(() => {
    if (!carregando) return;
    const tick = () =>
      setSegundos(Math.max(0, Math.floor((Date.now() - emVooDesde) / 1000)));
    tick();
    const t = window.setInterval(tick, 1000);
    return () => window.clearInterval(t);
  }, [carregando]);

  const filtrados = useMemo(() => {
    const q = busca.trim().toLowerCase();
    if (!q) return grupos;
    return grupos.filter((g) => g.nome.toLowerCase().includes(q));
  }, [grupos, busca]);

  const linkAtual = value?.tipo === "link" ? value.link : "";
  const jidAtual = value?.tipo === "jid" ? value.group_jid : null;

  return (
    <div className="space-y-3">
      {/* alternador lista <-> link */}
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs" style={{ color: "var(--text-3)" }}>
          {modoLink
            ? "Cole o link de convite do grupo (o chip entra por ele)."
            : "Escolha o grupo que o chip já participa."}
        </p>
        <button
          type="button"
          className="btn-ghost btn text-xs shrink-0"
          onClick={() => {
            setModoLink((m) => !m);
            onChange(null);
          }}
        >
          {modoLink ? (
            <>
              <ListChecks size={14} strokeWidth={1.75} aria-hidden />
              escolher na lista
            </>
          ) : (
            <>
              <Link2 size={14} strokeWidth={1.75} aria-hidden />
              prefiro colar o link
            </>
          )}
        </button>
      </div>

      {modoLink ? (
        <div className="space-y-2">
          {erro && (
            <p className="text-xs" style={{ color: "var(--warn-soft)" }}>
              Lista indisponível: {erro}
            </p>
          )}
          <input
            className="input w-full"
            placeholder="https://chat.whatsapp.com/..."
            value={linkAtual}
            onChange={(e) => {
              const v = e.target.value;
              onChange(v.trim() ? { tipo: "link", link: v } : null);
            }}
          />
        </div>
      ) : (
        <div className="space-y-2">
          <div className="relative">
            <Search
              size={14}
              strokeWidth={1.75}
              aria-hidden
              className="absolute left-3 top-1/2 -translate-y-1/2"
              style={{ color: "var(--text-3)" }}
            />
            <input
              className="input w-full pl-8 disabled:cursor-not-allowed disabled:opacity-50"
              placeholder="Buscar grupo pelo nome…"
              value={busca}
              onChange={(e) => setBusca(e.target.value)}
              disabled={carregando}
            />
          </div>

          {carregando ? (
            <p
              className="flex items-center gap-2 text-sm"
              style={{ color: "var(--text-3)" }}
              aria-live="polite"
            >
              <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden />
              <span>
                Carregando grupos do chip há <span className="num">{segundos} s</span>.
                Costuma levar cerca de 30 s.
              </span>
            </p>
          ) : (
            <div
              className="max-h-56 divide-y divide-ink-800 overflow-y-auto border"
              style={{ borderColor: "var(--border-1)", borderRadius: "var(--r-ctl)" }}
            >
              {filtrados.length === 0 ? (
                <p className="p-3 text-sm" style={{ color: "var(--text-3)" }}>
                  {grupos.length === 0
                    ? erro
                      ? `Não consegui carregar a lista (${erro}). Recarregue ou cole o link.`
                      : "O chip não participa de nenhum grupo ainda."
                    : "Nenhum grupo com esse nome."}
                </p>
              ) : (
                filtrados.map((g) => {
                  const ativo = jidAtual === g.group_jid;
                  return (
                    <button
                      key={g.group_jid}
                      type="button"
                      onClick={() =>
                        onChange(
                          ativo ? null : { tipo: "jid", group_jid: g.group_jid, nome: g.nome },
                        )
                      }
                      className={`flex w-full items-center gap-3 p-2.5 text-left transition-colors focus-visible:outline-none ${
                        ativo ? "bg-accent-soft" : "hover:bg-ink-800 focus-visible:bg-ink-800"
                      }`}
                    >
                      {g.foto_url ? (
                        <img
                          src={g.foto_url}
                          alt=""
                          className="h-8 w-8 shrink-0 rounded-full object-cover"
                        />
                      ) : (
                        <span
                          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold"
                          style={{ background: "var(--glass-2)", color: "var(--text-2)" }}
                        >
                          {iniciais(g.nome)}
                        </span>
                      )}
                      <span className="min-w-0 flex-1">
                        <span className={`block truncate text-sm ${ativo ? "font-semibold text-ink-100" : "text-ink-100"}`}>
                          {g.nome}
                        </span>
                        {g.participantes !== null && (
                          <span
                            className="num flex items-center gap-1 text-[11px]"
                            style={{ color: "var(--text-3)" }}
                          >
                            <Users size={11} strokeWidth={1.75} aria-hidden />
                            {g.participantes} participante{g.participantes === 1 ? "" : "s"}
                          </span>
                        )}
                      </span>
                      {ativo && (
                        <span className="status-dot bg-accent shrink-0" aria-hidden />
                      )}
                    </button>
                  );
                })
              )}
            </div>
          )}

          <button
            type="button"
            className="btn-ghost btn text-xs"
            disabled={carregando}
            onClick={() => setRecarregarKey((k) => k + 1)}
          >
            <RefreshCw size={13} strokeWidth={1.75} aria-hidden />
            recarregar lista
          </button>
        </div>
      )}
    </div>
  );
}
