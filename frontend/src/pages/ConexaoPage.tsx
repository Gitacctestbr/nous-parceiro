import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import {
  AlertTriangle,
  Check,
  Loader2,
  Power,
  QrCode,
  RefreshCw,
  ShieldAlert,
  Smartphone,
  Wifi,
  WifiOff,
} from "lucide-react";
import { minutosOffline, setChipSnapshot, useChipStatus } from "@/hooks/useChipStatus";
import { api } from "@/lib/api";
import { LiquidBlob } from "@/components/motion";

/** Label numerada de seção + régua fina. */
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

/*
 * Superfícies de feedback do tema MONO: fundo 8% + borda suave + texto cheio
 * da cor de status. Inline mínimo: a fundação ainda não tem classe de banner.
 */
const SURF_DANGER: CSSProperties = {
  background: "var(--danger-bg)",
  border: "1px solid var(--danger-line)",
  borderRadius: "var(--r-ctl)",
  color: "var(--danger-soft)",
};
const SURF_OK: CSSProperties = {
  background: "var(--ok-bg)",
  border: "1px solid var(--ok-line)",
  borderRadius: "var(--r-card-sm)",
  color: "var(--ok-soft)",
};
const SURF_WARN: CSSProperties = {
  background: "var(--warn-bg)",
  border: "1px solid var(--warn-line)",
  borderRadius: "var(--r-ctl)",
  color: "var(--warn-soft)",
};
/** Aviso de simulação DENTRO do painel preto: contorno fino, texto claro. */
const SURF_MOCK_ESCURO: CSSProperties = {
  background: "transparent",
  border: "1px solid var(--line-ink)",
  borderRadius: "var(--r-ctl)",
  color: "var(--on-ink-2)",
};
const SURF_NEUTRA: CSSProperties = {
  background: "var(--glass-2)",
  border: "1px solid var(--border-1)",
  borderRadius: "var(--r-ctl)",
  color: "var(--text-2)",
};
/** Painel interno (QR e pairing): superfície aninhada clara. */
const PAINEL_SOLIDO: CSSProperties = {
  background: "var(--bg-2)",
  border: "1px solid var(--border-1)",
  borderRadius: "var(--r-card-sm)",
};
/** Borda sutil pro .btn-ghost com contorno (a fundação não tem .btn-outline). */
const BORDA_BTN: CSSProperties = { borderColor: "var(--border-2)" };

function soDigitos(s: string): string {
  return s.replace(/\D/g, "");
}

function formatarNumeroDisplay(digitos: string | null): string {
  const d = soDigitos(digitos ?? "");
  if (!d) return "";
  if (d.length <= 2) return `+${d}`;
  if (d.length <= 4) return `+${d.slice(0, 2)} (${d.slice(2)}`;
  if (d.length <= 9) return `+${d.slice(0, 2)} (${d.slice(2, 4)}) ${d.slice(4)}`;
  return `+${d.slice(0, 2)} (${d.slice(2, 4)}) ${d.slice(4, 9)}-${d.slice(9, 13)}`;
}

type Conexao = Awaited<ReturnType<typeof api.whatsappConectar>>;

export function ConexaoPage() {
  const { status, erroRede } = useChipStatus();

  const conectado = !!status?.conectado;
  const mock = !!status?.mock;

  const [numero, setNumero] = useState("");
  const [conexao, setConexao] = useState<Conexao | null>(null);
  const [carregando, setCarregando] = useState<null | "qr" | "pairing" | "reiniciar" | "desconectar">(null);
  const [erroAcao, setErroAcao] = useState<string | null>(null);
  const [avisoAcao, setAvisoAcao] = useState<string | null>(null);
  const [confirmarTroca, setConfirmarTroca] = useState(false);
  // Quando o chip conecta enquanto o operador está nesta tela, celebra e limpa o QR.
  const [conectouAgora, setConectouAgora] = useState(false);

  const esperandoPareamento = conexao !== null && !conexao.ja_conectado && !conectado;

  // Detecção rápida de conexão: enquanto um QR/código está na tela, faz um poll
  // curto (o poller global é de 20s; aqui queremos feedback em segundos).
  const jaEstavaConectado = useRef(conectado);
  useEffect(() => {
    if (!esperandoPareamento) return;
    const t = window.setInterval(async () => {
      try {
        const s = await api.whatsappStatus();
        if (s.conectado) {
          // Empurra o status novo pro poller compartilhado no MESMO tick: assim
          // `conectado` vira true na hora (banner de sucesso aparece, formulário
          // some), sem esperar o ciclo de 20s do poller global.
          setChipSnapshot(s);
          setConexao(null);
          setAvisoAcao(null);
          window.clearInterval(t);
        }
      } catch {
        // silencioso — o banner global já cobre backend fora
      }
    }, 3000);
    return () => window.clearInterval(t);
  }, [esperandoPareamento]);

  // Celebra a conexão independente de QUAL poller detectou primeiro (o local de
  // 3s ou o global de 20s). O guard `conexao !== null` evita festa falsa quando
  // a página abre com o chip já conectado.
  useEffect(() => {
    if (conectado && conexao !== null && !conexao.ja_conectado) {
      setConectouAgora(true);
      setConexao(null);
    }
  }, [conectado, conexao]);

  // Se o chip cair de novo depois de ter conectado nesta sessão, reseta a festa.
  useEffect(() => {
    if (conectado) jaEstavaConectado.current = true;
    if (!conectado && jaEstavaConectado.current) setConectouAgora(false);
  }, [conectado]);

  async function gerarQr() {
    setErroAcao(null);
    setAvisoAcao(null);
    setCarregando("qr");
    try {
      const r = await api.whatsappConectar(null);
      setConexao(r);
      if (r.erro) setErroAcao(r.erro);
      else if (r.ja_conectado) setAvisoAcao("O chip já está conectado.");
    } catch (e) {
      setErroAcao((e as Error).message);
    } finally {
      setCarregando(null);
    }
  }

  async function gerarPairing() {
    setErroAcao(null);
    setAvisoAcao(null);
    const d = soDigitos(numero);
    if (d.length < 12) {
      setErroAcao("Digite o número completo com DDI e DDD (ex: 55 11 99999-9999).");
      return;
    }
    setCarregando("pairing");
    try {
      const r = await api.whatsappConectar(d);
      setConexao(r);
      if (r.erro) setErroAcao(r.erro);
      else if (r.ja_conectado) setAvisoAcao("O chip já está conectado.");
      else if (!r.pairing_code)
        setAvisoAcao("O WhatsApp não devolveu código pra este número. Use o QR Code ao lado.");
    } catch (e) {
      setErroAcao((e as Error).message);
    } finally {
      setCarregando(null);
    }
  }

  async function reiniciar() {
    setErroAcao(null);
    setAvisoAcao(null);
    setConexao(null);
    setCarregando("reiniciar");
    try {
      const r = await api.whatsappReiniciar();
      if (r.throttled) setAvisoAcao(r.erro ?? "Aguarde um pouco antes de reiniciar de novo.");
      else if (r.erro) setErroAcao(r.erro);
      else
        setAvisoAcao(
          "Chip reiniciado. A reconexão leva alguns segundos; o status acima atualiza sozinho.",
        );
    } catch (e) {
      setErroAcao((e as Error).message);
    } finally {
      setCarregando(null);
    }
  }

  async function desconectar() {
    setErroAcao(null);
    setAvisoAcao(null);
    setCarregando("desconectar");
    try {
      const r = await api.whatsappDesconectar();
      if (r.erro) setErroAcao(r.erro);
      else {
        setConfirmarTroca(false);
        setConectouAgora(false);
        setAvisoAcao("Número desconectado. Agora gere o QR ou o código pra parear o novo WhatsApp.");
      }
    } catch (e) {
      setErroAcao((e as Error).message);
    } finally {
      setCarregando(null);
    }
  }

  const min = minutosOffline(status);
  const tempoFora =
    min === null ? "" : min < 60 ? `há ${min} min` : `há ${Math.floor(min / 60)}h${String(min % 60).padStart(2, "0")}`;

  // Estado do chip bem óbvio (só apresentação, sobre dados que o status já
  // traz): open verde (bolinha ao vivo), connecting âmbar, fechado vermelho,
  // simulação branca. O nome fica branco no painel preto; a cor mora na bolinha.
  const conectando = !conectado && !mock && status?.state === "connecting";
  const estadoChip = mock
    ? { nome: "Modo simulação", dot: "var(--on-ink-2)" }
    : conectado
      ? { nome: "Conectado", dot: "var(--ok)" }
      : conectando
        ? { nome: "Conectando…", dot: "var(--warn)" }
        : { nome: "Desconectado", dot: "var(--danger)" };

  return (
    <>
      <header className="mb-8">
        <h1 className="page-title">Conexão do WhatsApp</h1>
        <p className="mt-1 max-w-2xl text-sm" style={{ color: "var(--text-2)" }}>
          Cadastre ou reconecte aqui o WhatsApp que o Nous usa pra criar grupos e disparar as macros.
          Nada dos agendamentos se perde enquanto o chip está fora: as macros ficam guardadas e saem
          na hora marcada, assim que o chip voltar.
        </p>
      </header>

      <div className="max-w-2xl space-y-6">
        {/* 01 · STATUS (painel PRETO de contraste, como o "File Preview" da referência) */}
        <section className="reveal panel-dark p-6" style={{ "--i": 0 } as CSSProperties}>
          <LiquidBlob className="absolute -right-12 -top-16 h-56 w-56 opacity-80" />
          <div>
            <div className="label-tech">01 · Status do chip</div>
            <div className="mb-4 mt-1.5 h-px w-full" style={{ background: "var(--line-ink)" }} aria-hidden />
          </div>

          {erroRede ? (
            <div className="flex items-start gap-3 text-sm text-on-ink">
              <WifiOff
                size={18}
                strokeWidth={1.75}
                className="mt-0.5 shrink-0"
                style={{ color: "var(--danger)" }}
                aria-hidden
              />
              <div>
                <div className="font-medium">Servidor do Nous fora do ar.</div>
                <p className="mt-1 text-on-ink-2">
                  Sem resposta do servidor não dá pra ver nem mexer no chip. Verifique se o Nous está no ar.
                </p>
              </div>
            </div>
          ) : !status ? (
            <div className="flex items-center gap-2 text-sm text-on-ink-3">
              <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
              verificando…
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
              <div className="flex items-center gap-3">
                {conectado && !mock ? (
                  <span className="live-dot" aria-hidden />
                ) : (
                  <span
                    className="status-dot h-2.5 w-2.5"
                    style={{ background: estadoChip.dot }}
                    aria-hidden
                  />
                )}
                <div>
                  <div className="text-2xl font-light tracking-tight text-on-ink">
                    {estadoChip.nome}
                  </div>
                  <div className="label-tech num">
                    chip · {status.instancia ?? "—"}
                    {!conectado && !mock && tempoFora ? ` · fora ${tempoFora}` : ""}
                  </div>
                </div>
              </div>

              {conectado && status.numero && (
                <div className="flex items-center gap-2 text-sm">
                  <Smartphone size={16} strokeWidth={1.75} className="text-on-ink-3" aria-hidden />
                  <span className="num font-mono text-on-ink">
                    {formatarNumeroDisplay(status.numero)}
                  </span>
                </div>
              )}

              {!conectado && !mock && typeof status.restarts_hoje === "number" && status.restarts_hoje > 0 && (
                <div className="label-tech num">
                  {status.restarts_hoje} reconexão(ões) automática(s) hoje
                </div>
              )}
            </div>
          )}

          {mock && (
            <div className="mt-4 flex items-start gap-2 p-3 text-xs" style={SURF_MOCK_ESCURO}>
              <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
              <span>
                Este ambiente está em modo simulação (sem chip real). As ações abaixo não pareiam
                nenhum WhatsApp de verdade — em produção elas funcionam.
              </span>
            </div>
          )}
        </section>

        {/* Sucesso ao vivo */}
        {conectouAgora && conectado && (
          <div role="status" className="flex items-center gap-3 p-4 text-sm" style={SURF_OK}>
            <Check size={18} strokeWidth={2} className="shrink-0" aria-hidden />
            <div>
              <span className="font-semibold">WhatsApp conectado!</span>{" "}
              {status?.numero ? (
                <>Número <span className="num font-mono">{formatarNumeroDisplay(status.numero)}</span> ativo. </>
              ) : null}
              A cadência voltou a rodar normalmente.
            </div>
          </div>
        )}

        {/* Feedback de ação */}
        {erroAcao && (
          <div role="alert" className="flex items-start gap-3 p-4 text-sm" style={SURF_DANGER}>
            <AlertTriangle size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
            <span>{erroAcao}</span>
          </div>
        )}
        {avisoAcao && !erroAcao && (
          <div className="flex items-start gap-3 p-4 text-sm" style={SURF_NEUTRA}>
            <Wifi
              size={16}
              strokeWidth={1.75}
              className="mt-0.5 shrink-0"
              style={{ color: "var(--ink)" }}
              aria-hidden
            />
            <span>{avisoAcao}</span>
          </div>
        )}

        {/* Quando conectado: só oferece trocar de número */}
        {conectado && !conectouAgora && (
          <section className="reveal card p-5" style={{ "--i": 1 } as CSSProperties}>
            <SecaoLabel numero="02" nome="Trocar de número" />
            <p className="text-sm" style={{ color: "var(--text-2)" }}>
              O chip está conectado e funcionando. Só troque de número se o atual foi bloqueado ou
              você quer usar outro WhatsApp. Isso desconecta o número de agora.
            </p>
            <div className="mt-3 flex items-start gap-2 p-3 text-xs" style={SURF_WARN}>
              <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden />
              <span>
                Atenção: os grupos que este número já criou continuam pertencendo a ele. Se você
                parear um número novo, ele não estará nesses grupos, e as macros das calls que já
                tinham grupo vão falhar. Nesses casos, recrie o grupo e reconecte cada call pela
                opção "Já tenho o grupo" na criação da call.
              </span>
            </div>
            {!confirmarTroca ? (
              <button
                type="button"
                onClick={() => setConfirmarTroca(true)}
                className="btn-danger mt-4"
                disabled={mock}
              >
                <Power size={16} strokeWidth={1.75} aria-hidden />
                Desconectar número atual
              </button>
            ) : (
              <div className="mt-4 flex flex-wrap items-center gap-3 p-3" style={SURF_DANGER}>
                <ShieldAlert size={18} strokeWidth={1.75} className="shrink-0" aria-hidden />
                <span className="text-sm">
                  Tem certeza? O WhatsApp atual será desconectado e a cadência para até você parear outro.
                </span>
                <div className="ml-auto flex gap-2">
                  <button type="button" onClick={() => setConfirmarTroca(false)} className="btn-ghost text-xs">
                    Cancelar
                  </button>
                  <button
                    type="button"
                    onClick={desconectar}
                    className="btn-danger text-xs"
                    disabled={carregando === "desconectar"}
                  >
                    {carregando === "desconectar" && (
                      <Loader2 size={14} strokeWidth={1.75} className="animate-spin" aria-hidden />
                    )}
                    Sim, desconectar
                  </button>
                </div>
              </div>
            )}
          </section>
        )}

        {/* Quando NÃO conectado: caminhos de reconexão */}
        {!conectado && (
          <>
            {/* 02 · Mesmo número (restart) */}
            <section className="reveal card p-5" style={{ "--i": 1 } as CSSProperties}>
              <SecaoLabel numero="02" nome="Reconectar o mesmo número" />
              <p className="text-sm" style={{ color: "var(--text-2)" }}>
                Se o número não mudou e só caiu, comece por aqui: reinicia a sessão sem precisar
                escanear nada. Costuma resolver quando o chip travou.
              </p>
              <button
                type="button"
                onClick={reiniciar}
                className="btn-ghost mt-4"
                style={BORDA_BTN}
                disabled={carregando === "reiniciar" || mock}
              >
                {carregando === "reiniciar" ? (
                  <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                ) : (
                  <RefreshCw size={16} strokeWidth={1.75} aria-hidden />
                )}
                Reiniciar chip
              </button>
            </section>

            {/* 03 · Parear (QR ou número) */}
            <section className="reveal card p-5" style={{ "--i": 2 } as CSSProperties}>
              <SecaoLabel numero="03" nome="Conectar um WhatsApp" />
              <p className="text-sm" style={{ color: "var(--text-2)" }}>
                Trocou de número, ou o reinício não resolveu? Pareie o WhatsApp que você quer usar,
                de um dos dois jeitos abaixo. No celular:{" "}
                <span style={{ color: "var(--text-1)" }}>
                  WhatsApp → Aparelhos conectados → Conectar aparelho
                </span>
                .
              </p>

              <div className="mt-5 grid gap-5 sm:grid-cols-2">
                {/* QR */}
                <div className="p-4" style={PAINEL_SOLIDO}>
                  <div
                    className="flex items-center gap-2 text-sm font-medium"
                    style={{ color: "var(--text-1)" }}
                  >
                    <QrCode
                      size={16}
                      strokeWidth={1.75}
                      style={{ color: "var(--ink)" }}
                      aria-hidden
                    />
                    Escanear QR Code
                  </div>
                  <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                    Em Conectar aparelho, aponte a câmera do celular pra este código.
                  </p>

                  {conexao?.qr_base64 ? (
                    <div className="mt-3">
                      <img
                        src={conexao.qr_base64}
                        alt="QR Code pra conectar o WhatsApp"
                        className="mx-auto h-48 w-48 rounded-lg bg-white p-2"
                      />
                      <p className="mt-2 text-center text-[11px]" style={{ color: "var(--text-3)" }}>
                        O código expira em ~1 minuto. Gere outro se precisar.
                      </p>
                    </div>
                  ) : (
                    <div
                      className="mt-3 flex h-48 items-center justify-center text-xs"
                      style={{
                        border: "1px dashed var(--border-1)",
                        borderRadius: "var(--r-ctl)",
                        color: "var(--text-3)",
                      }}
                    >
                      nenhum QR gerado ainda
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={gerarQr}
                    className="btn-primary mt-3 w-full"
                    disabled={carregando === "qr" || mock}
                  >
                    {carregando === "qr" ? (
                      <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                    ) : (
                      <QrCode size={16} strokeWidth={1.75} aria-hidden />
                    )}
                    {conexao?.qr_base64 ? "Gerar novo QR" : "Gerar QR Code"}
                  </button>
                </div>

                {/* Número → pairing code */}
                <div className="p-4" style={PAINEL_SOLIDO}>
                  <div
                    className="flex items-center gap-2 text-sm font-medium"
                    style={{ color: "var(--text-1)" }}
                  >
                    <Smartphone
                      size={16}
                      strokeWidth={1.75}
                      style={{ color: "var(--ink)" }}
                      aria-hidden
                    />
                    Conectar pelo número
                  </div>
                  <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                    Em Conectar aparelho, toque em{" "}
                    <span style={{ color: "var(--text-1)" }}>
                      Conectar com número de telefone
                    </span>{" "}
                    e digite o código.
                  </p>

                  <label className="label mt-3" htmlFor="cx-numero">
                    Número do WhatsApp (com DDI)
                  </label>
                  <input
                    id="cx-numero"
                    className="input mt-1 font-mono"
                    placeholder="+55 (11) 99999-9999"
                    value={formatarNumeroDisplay(numero)}
                    onChange={(e) => setNumero(soDigitos(e.target.value).slice(0, 13))}
                    inputMode="tel"
                    autoComplete="off"
                  />

                  {conexao?.pairing_code && (
                    <div
                      className="mt-3 p-3 text-center"
                      style={{
                        background: "var(--card)",
                        border: "1px solid var(--border-2)",
                        borderRadius: "var(--r-ctl)",
                      }}
                    >
                      <div className="label-tech">código de pareamento</div>
                      <div
                        className="num mt-1 select-all font-mono text-2xl font-bold tracking-[0.3em]"
                        style={{ color: "var(--ink)" }}
                      >
                        {conexao.pairing_code}
                      </div>
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={gerarPairing}
                    className="btn-ghost mt-3 w-full"
                    style={BORDA_BTN}
                    disabled={carregando === "pairing" || mock}
                  >
                    {carregando === "pairing" ? (
                      <Loader2 size={16} strokeWidth={1.75} className="animate-spin" aria-hidden />
                    ) : (
                      <Smartphone size={16} strokeWidth={1.75} aria-hidden />
                    )}
                    {conexao?.pairing_code ? "Gerar novo código" : "Gerar código"}
                  </button>
                </div>
              </div>

              {esperandoPareamento && (
                <div className="mt-4 flex items-center gap-2 text-sm" style={{ color: "var(--text-2)" }}>
                  <Loader2
                    size={16}
                    strokeWidth={1.75}
                    className="animate-spin"
                    style={{ color: "var(--ink)" }}
                    aria-hidden
                  />
                  Aguardando você parear no celular… assim que conectar, esta tela avisa sozinha.
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </>
  );
}
