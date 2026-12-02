/**
 * Regra de horário automático das macros por posição no funil.
 *
 * ⚠️ Esta é a regra viva mais sensível do frontend: ela decide QUANDO cada
 * mensagem sai. Ela mora aqui, e não dentro de uma página, porque a tela de
 * criar e a tela de editar precisam usar EXATAMENTE a mesma conta. Se cada uma
 * tivesse a sua cópia, editar uma call recalcularia horários diferentes dos do
 * cadastro, que é justamente a classe de erro que originou a feature de edição.
 *
 * Desde 22/10/2026 (decisão do gestor) as posições 1 a 6 seguem a REGRA PELA
 * DISTÂNCIA até a call. A fonte única é o backend
 * (`backend/app/services/regra_cadencia.py`); `planejar()` abaixo é o ESPELHO
 * dela, linha a linha. Um teste de paridade (`scripts/paridade-cadencia.mjs`,
 * `npm run test:paridade`) roda este arquivo contra a MESMA tabela de casos do
 * pytest (`backend/tests/fixtures/regra_cadencia_casos.json`). Mudou a regra
 * de um lado, muda do outro e a tabela, senão o teste quebra.
 *
 * A tela de NOVA call usa o plano do backend (`POST /api/calls/plano-preview`),
 * que já sabe se o privado do dia vai sair. O espelho serve à tela de EDITAR
 * (macro 4) e ao teste de paridade.
 *
 * Textos de `motivo` aparecem na tela: sem dois-pontos, sem travessão, iguais
 * aos do backend letra por letra (a tabela compara o texto exato).
 */
import { paraInputDatetime } from "@/lib/formato";

// ── Relógio de Brasília (independe do fuso do navegador) ──────────────────

const FUSO = "America/Sao_Paulo";
const MIN = 60_000;
const HORA = 60 * MIN;
const DIA_MS = 24 * HORA;

const formatoBR = new Intl.DateTimeFormat("en-US", {
  timeZone: FUSO,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

interface PartesBR {
  /** Dia de calendário em Brasília, como número de dias desde 1970-01-01. */
  dia: number;
  hora: number;
  minuto: number;
}

function partesBR(ms: number): PartesBR & { offset: number } {
  const p: Record<string, number> = {};
  for (const parte of formatoBR.formatToParts(new Date(ms))) {
    if (parte.type !== "literal") p[parte.type] = Number(parte.value);
  }
  const comoUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
  return {
    dia: Math.floor(Date.UTC(p.year, p.month - 1, p.day) / DIA_MS),
    hora: p.hour,
    minuto: p.minute,
    // quanto o relógio de Brasília está à frente do UTC (BRT = -3h)
    offset: comoUtc - Math.floor(ms / 1000) * 1000,
  };
}

/** Horário de relógio de Brasília num dia (espelho de `no_dia`). */
function noDia(dia: number, hora: number, minuto: number): number {
  const ingenuo = dia * DIA_MS + hora * HORA + minuto * MIN;
  let ms = ingenuo - partesBR(ingenuo).offset;
  // segunda passada: acerta a borda de horário de verão, se um dia voltar
  ms = ingenuo - partesBR(ms).offset;
  return ms;
}

function diaBR(ms: number): number {
  return partesBR(ms).dia;
}

/** Trunca no minuto: os horários do plano são sempre de minuto cheio. */
function minuto(ms: number): number {
  return Math.floor(ms / MIN) * MIN;
}

function paraMs(valor: string | Date, campo: string): number {
  if (typeof valor === "string" && !/(Z|[+-]\d{2}:?\d{2})$/i.test(valor.trim())) {
    throw new Error(`${campo} sem fuso`);
  }
  const ms = new Date(valor).getTime();
  if (Number.isNaN(ms)) throw new Error(`${campo} inválido`);
  return ms;
}

// ── A regra (espelho de regra_cadencia.py) ────────────────────────────────

export const POSICOES_DA_REGRA = new Set([1, 2, 3, 4, 5, 6, 7, 8]);
/** Posições presas na hora da call (29/10/2026): minutos antes da call, depois do link (M6). */
export const POSICOES_NA_CALL = new Map<number, number>([[7, 10 * MIN], [8, 0]]);
/** Ordem de corte quando não cabe (véspera primeiro, como a redistribuição já faz). */
const ORDEM_DE_CORTE = [3, 2, 4];
const JANELA_INICIO = { hora: 7, minuto: 30 };
const JANELA_FIM = { hora: 21, minuto: 0 };
const INTERVALO_VIZINHAS = 15 * MIN;

export const MOTIVO = {
  M1: "sai assim que o lead entrar no grupo",
  M2_HOJE: "15min depois da entrada do lead (call hoje)",
  M2_AMANHA: "1h depois da entrada do lead (call amanhã)",
  M2_ANTEVESPERA: "antevéspera às 11h",
  M2_ANTEVESPERA_HOJE: "1h depois da entrada do lead (a antevéspera é hoje)",
  M3_HOJE: "1h depois da macro 2 (call hoje)",
  M3_AMANHA_19H: "hoje às 19h (call amanhã)",
  M3_AMANHA_DEPOIS_M2: "1h depois da macro 2 (call amanhã)",
  M3_VESPERA: "véspera às 16h",
  M4_PRIVADO: "2h depois do privado do dia",
  M4_PRIVADO_TETO: "30min antes da macro 5 (o privado do dia sai cedo)",
  M4_PRIVADO_COBRE: "o privado do dia já leva o tudo pronto",
  M4_MANHA: "manhã do dia da call (7h30 com call até 10h, senão 8h30)",
  M4_HOJE: "15min depois da macro {anterior} (call hoje)",
  M4_HOJE_ENTRADA: "15min depois da entrada do lead (call hoje)",
  M5: "1h antes da call",
  M6: "30min antes da call",
  M6_JA: "sai assim que possível (a call está muito perto)",
  M7: "10min antes da call",
  M8: "na hora da call, com o link",
  PASSOU: "o horário já passou",
  CALL_PASSOU: "a call já passou",
  NAO_COUBE: "não coube antes da {ancora}",
  FORA_DA_REGRA: "posição fora da regra automática, vale o horário do catálogo",
  AJUSTE_JANELA: " (fora da janela do grupo, 7h30 às 21h, foi pro próximo horário)",
  AJUSTE_ORDEM: " (15min depois da anterior)",
} as const;

/** O que a regra decidiu pra uma posição do funil (mesmo formato do backend). */
export interface MacroPlanejada {
  posicao: number;
  /** ISO UTC, ou null quando a macro fica de fora (ou está fora da regra). */
  previsto_para: string | null;
  incluida: boolean;
  depende_da_entrada: boolean;
  motivo: string;
  /** false = posição fora de 1..6: vale o horário do catálogo, como sempre foi. */
  na_regra: boolean;
}

export interface EntradaPlano {
  agora: string | Date;
  dataHoraCall: string | Date;
  /** Posições das macros ativas do funil. */
  posicoes: number[];
  /** Quando o lead entrou no grupo. null = ainda não entrou (vira estimativa "se entrar agora"). */
  entrouEm?: string | Date | null;
  /** Horário do privado do dia. null = o privado do dia não vai sair. */
  horarioPrivadoDia?: string | Date | null;
}

interface Bruto {
  horario: number | null;
  motivo: string;
  depende: boolean;
  /** Horário relativo à M2 já encaixada (M3 de hoje, e de amanhã depois das 19h). */
  depoisDaM2: number | null;
  /** 15min depois da última macro anterior que ficou no encaixe (M4 de call hoje sem privado do dia). */
  depoisDaAnterior: boolean;
}

function bruto(
  horario: number | null, motivo: string, depende: boolean, depoisDaM2: number | null = null, depoisDaAnterior = false,
): Bruto {
  return { horario, motivo, depende, depoisDaM2, depoisDaAnterior };
}

/** Antes das 7h30 vai pras 7h30 do mesmo dia; depois das 21h, pras 7h30 do dia seguinte. */
function ajustarJanela(horario: number): number {
  const dia = diaBR(horario);
  const inicio = noDia(dia, JANELA_INICIO.hora, JANELA_INICIO.minuto);
  const fim = noDia(dia, JANELA_FIM.hora, JANELA_FIM.minuto);
  if (horario < inicio) return inicio;
  if (horario > fim) return noDia(dia + 1, JANELA_INICIO.hora, JANELA_INICIO.minuto);
  return horario;
}

function brutosM2M3(
  d: number, agora: number, entrada: number, depende: boolean, entrou: boolean, diaCall: number,
): [Bruto, Bruto] {
  const hoje = diaBR(agora);
  if (d <= 0) {
    return [
      bruto(entrada + 15 * MIN, MOTIVO.M2_HOJE, depende),
      bruto(null, MOTIVO.M3_HOJE, depende, HORA),
    ];
  }
  if (d === 1) {
    const m2 = bruto(entrada + HORA, MOTIVO.M2_AMANHA, depende);
    const dezenove = noDia(hoje, 19, 0);
    const m3 = (m2.horario as number) >= dezenove
      ? bruto(null, MOTIVO.M3_AMANHA_DEPOIS_M2, depende, HORA)
      : bruto(dezenove, MOTIVO.M3_AMANHA_19H, depende);
    return [m2, m3];
  }
  const antevespera = diaCall - 2;
  const onze = noDia(antevespera, 11, 0);
  const m2 = antevespera === hoje && (agora >= onze || !entrou)
    ? bruto(entrada + HORA, MOTIVO.M2_ANTEVESPERA_HOJE, depende)
    : bruto(onze, MOTIVO.M2_ANTEVESPERA, false);
  return [m2, bruto(noDia(diaCall - 1, 16, 0), MOTIVO.M3_VESPERA, false)];
}

function brutoM4(
  d: number, call: number, diaCall: number, m5: number, privadoDia: number | null, depende: boolean,
): Bruto {
  if (privadoDia !== null) {
    const privado = minuto(privadoDia);
    const alvo = Math.min(privado + 2 * HORA, m5 - 30 * MIN);
    if (alvo - privado < 30 * MIN) return bruto(null, MOTIVO.M4_PRIVADO_COBRE, false);
    const motivo = alvo === privado + 2 * HORA ? MOTIVO.M4_PRIVADO : MOTIVO.M4_PRIVADO_TETO;
    return bruto(alvo, motivo, false);
  }
  // Call hoje sem o privado do dia: a manhã (7h30/8h30) quase sempre já
  // passou. A M4 segue a última macro anterior (horário no encaixe).
  if (d <= 0) return bruto(null, MOTIVO.M4_HOJE_ENTRADA, depende, null, true);
  const local = partesBR(call);
  const [hora, min] = local.hora * 60 + local.minuto <= 600 ? [7, 30] : [8, 30];
  return bruto(noDia(diaCall, hora, min), MOTIVO.M4_MANHA, false);
}

function linha(
  posicao: number, horario: number | null, incluida: boolean, depende: boolean, motivo: string, naRegra = true,
): MacroPlanejada {
  return {
    posicao,
    previsto_para: horario === null ? null : new Date(horario).toISOString(),
    incluida,
    depende_da_entrada: depende,
    motivo,
    na_regra: naRegra,
  };
}

/**
 * Plano das macros do funil (uma linha por posição pedida, em ordem).
 * Espelho de `regra_cadencia.planejar`: mesma ordem de decisão, mesmos textos.
 */
export function planejar(e: EntradaPlano): MacroPlanejada[] {
  const agora = minuto(paraMs(e.agora, "agora"));
  const call = paraMs(e.dataHoraCall, "data_hora_call");
  const pedidas = [...new Set(e.posicoes.map((p) => Math.trunc(p)))].sort((a, b) => a - b);
  const fora = new Map<number, MacroPlanejada>();
  for (const p of pedidas) {
    if (!POSICOES_DA_REGRA.has(p)) fora.set(p, linha(p, null, true, false, MOTIVO.FORA_DA_REGRA, false));
  }
  const pos = new Set(pedidas.filter((p) => POSICOES_DA_REGRA.has(p)));
  const res = new Map<number, MacroPlanejada>();
  const montar = () => pedidas.map((p) => (res.get(p) ?? fora.get(p)) as MacroPlanejada);

  if (call <= agora) {
    pos.forEach((p) => res.set(p, linha(p, null, false, false, MOTIVO.CALL_PASSOU)));
    return montar();
  }

  const entrouEm = e.entrouEm ? minuto(paraMs(e.entrouEm, "entrou_em")) : null;
  const entrada = entrouEm ?? agora;
  const depende = entrouEm === null;
  const diaCall = diaBR(call);
  const d = diaCall - diaBR(agora);
  const m5 = call - HORA;
  const m6 = call - 30 * MIN;
  const privado = e.horarioPrivadoDia ? paraMs(e.horarioPrivadoDia, "horario_privado_dia") : null;

  const [m2, m3] = brutosM2M3(d, agora, entrada, depende, entrouEm !== null, diaCall);
  const brutos = new Map<number, Bruto>([[2, m2], [3, m3], [4, brutoM4(d, call, diaCall, m5, privado, depende)]]);

  if (pos.has(1)) res.set(1, linha(1, entrada, true, depende, MOTIVO.M1));
  if (pos.has(5)) {
    res.set(5, m5 >= agora ? linha(5, m5, true, false, MOTIVO.M5) : linha(5, null, false, false, MOTIVO.PASSOU));
  }
  if (pos.has(6)) {
    res.set(6, m6 >= agora ? linha(6, m6, true, false, MOTIVO.M6) : linha(6, agora, true, false, MOTIVO.M6_JA));
  }
  if (pos.has(7)) {
    const m7 = call - (POSICOES_NA_CALL.get(7) as number);
    res.set(7, m7 >= agora ? linha(7, m7, true, false, MOTIVO.M7) : linha(7, null, false, false, MOTIVO.PASSOU));
  }
  if (pos.has(8)) res.set(8, linha(8, call - (POSICOES_NA_CALL.get(8) as number), true, false, MOTIVO.M8));

  // Posições 2, 3 e 4: primeiro o que a regra já exclui (sem horário ou passado)
  let candidatas: number[] = [];
  for (const p of [2, 3, 4]) {
    if (!pos.has(p)) continue;
    const b = brutos.get(p) as Bruto;
    if (b.horario === null && b.depoisDaM2 === null && !b.depoisDaAnterior) {
      res.set(p, linha(p, null, false, false, b.motivo));
    } else if (b.horario !== null && b.horario < agora) {
      res.set(p, linha(p, null, false, false, MOTIVO.PASSOU));
    } else {
      candidatas.push(p);
    }
  }

  // Âncora: as posições 2 a 4 precisam caber 15min antes dela
  let ancoraNome: string;
  let ancora: number;
  if (pos.has(5) && res.get(5)?.incluida) {
    [ancoraNome, ancora] = ["macro 5", m5];
  } else if (pos.has(6)) {
    [ancoraNome, ancora] = ["macro 6", new Date(res.get(6)?.previsto_para as string).getTime()];
  } else {
    [ancoraNome, ancora] = ["call", call];
  }
  const limite = ancora - INTERVALO_VIZINHAS;
  const anteriorInicial = pos.has(1) ? entrada : null;
  const m2NaJanela = ajustarJanela(m2.horario as number);

  /** Horário e motivo de cada posição da lista, em ordem, e se tudo cabe. */
  function encaixar(lista: number[]): [Map<number, [number, string]>, boolean] {
    const saida = new Map<number, [number, string]>();
    let anterior = anteriorInicial;
    let anteriorPos: number | null = anteriorInicial !== null ? 1 : null;
    for (const p of lista) {
      const b = brutos.get(p) as Bruto;
      let motivo = b.motivo;
      let nominal: number;
      if (b.depoisDaM2 !== null) {
        nominal = (saida.get(2)?.[0] ?? m2NaJanela) + b.depoisDaM2;
      } else if (b.depoisDaAnterior) {
        nominal = (anterior ?? entrada) + INTERVALO_VIZINHAS;
        if (anteriorPos !== null) motivo = MOTIVO.M4_HOJE.replace("{anterior}", String(anteriorPos));
      } else {
        nominal = b.horario as number;
      }
      let horario = nominal;
      let ajuste = "";
      if (anterior !== null && horario < anterior + INTERVALO_VIZINHAS) {
        horario = anterior + INTERVALO_VIZINHAS;
        ajuste = MOTIVO.AJUSTE_ORDEM;
      }
      const naJanela = ajustarJanela(horario);
      if (naJanela !== horario) {
        horario = naJanela;
        ajuste = MOTIVO.AJUSTE_JANELA;
      }
      saida.set(p, [horario, motivo + ajuste]);
      anterior = horario;
      anteriorPos = p;
    }
    return [saida, [...saida.values()].every(([h]) => h <= limite)];
  }

  const cortadas: number[] = [];
  let [encaixe, cabe] = encaixar(candidatas);
  while (!cabe) {
    let escolhida = ORDEM_DE_CORTE.find(
      (p) => candidatas.includes(p) && encaixar(candidatas.filter((q) => q !== p))[1],
    );
    if (escolhida === undefined) escolhida = ORDEM_DE_CORTE.find((p) => candidatas.includes(p)) as number;
    candidatas = candidatas.filter((q) => q !== escolhida);
    cortadas.push(escolhida);
    [encaixe, cabe] = encaixar(candidatas);
  }

  for (const p of cortadas) {
    res.set(p, linha(p, null, false, false, MOTIVO.NAO_COUBE.replace("{ancora}", ancoraNome)));
  }
  encaixe.forEach(([horario, motivo], p) => {
    res.set(p, linha(p, horario, true, (brutos.get(p) as Bruto).depende, motivo));
  });
  return montar();
}

// ── Privado do dia (espelho do "dia" de lembrete_privado/regra.py) ─────────

/**
 * Horário em que o lembrete do DIA sairia pra uma call: 8h, ou 7h30 com call
 * antes das 10h, nunca depois de call menos 1h15 e nunca antes das 7h. null
 * quando não cabe (call cedo demais) ou o horário já passou. Só o horário:
 * se ele VAI sair (chave ligada, modo teste, freio, lead no grupo) é com quem chama.
 */
export function horarioPrivadoDoDia(dataHoraCall: string | Date, agora: string | Date): string | null {
  const call = paraMs(dataHoraCall, "data_hora_call");
  const ag = paraMs(agora, "agora");
  if (call <= ag) return null;
  const dia = diaBR(call);
  const alvo = partesBR(call).hora < 10 ? noDia(dia, 7, 30) : noDia(dia, 8, 0);
  const teto = call - (HORA + 15 * MIN);
  if (teto < noDia(dia, 7, 0)) return null;
  const horario = Math.min(alvo, teto);
  return horario < ag ? null : new Date(horario).toISOString();
}

// ── Helpers das telas ─────────────────────────────────────────────────────

/** Posições com horário AUTOMÁTICO na tela de nova call (todas as da regra). */
export const POSICOES_AUTO = POSICOES_DA_REGRA;

/** Posições cujo horário automático o gestor pode sobrescrever ("editar"). */
export const POSICOES_EDITAVEIS = new Set([2, 3, 4]);

/**
 * Posições automáticas na tela de EDITAR call. A edição continua mandando
 * horário explícito pra cada macro (o backend edita com
 * `regra_pela_distancia=False`), então nela as macros 2 e 3 seguem andando
 * junto com a call, como sempre andaram, e podem ser ajustadas na mão.
 * A macro 4 segue a regra nova (privado do dia + 2h) quando o privado do dia
 * vai sair de verdade, ver `autoHorarioPorPosicao`.
 */
export const POSICOES_AUTO_EDICAO = new Set([1, 4, 5, 6, 7, 8]);

export function rotuloAuto(posicao: number): string {
  if (posicao === 1) return "assim que o lead entrar no grupo";
  if (posicao === 2) return "pela distância até a call";
  if (posicao === 3) return "pela distância até a call";
  if (posicao === 4) return "manhã do dia da call";
  if (posicao === 5) return "1h antes da call";
  if (posicao === 6) return "30min antes da call";
  if (posicao === 7) return "10min antes da call";
  if (posicao === 8) return "na hora da call, com o link";
  return "";
}

/**
 * Horário automático (datetime-local) de uma macro na tela de EDITAR, pela
 * posição + horário da call. Posições 1, 5 e 6 como sempre foram. Posição 4
 * pela regra nova quando `horarioPrivadoDia` vem preenchido (o privado do dia
 * vai sair de verdade); sem ele, ou se a regra deixaria a macro 4 de fora, a
 * regra antiga (7h30 com call até 10h, senão 8h30).
 */
export function autoHorarioPorPosicao(
  posicao: number,
  dataHoraLocal: string,
  opcoes?: { horarioPrivadoDia?: string | null; agora?: Date },
): string | null {
  if (!dataHoraLocal) return null;
  const call = new Date(dataHoraLocal);
  if (Number.isNaN(call.getTime())) return null;
  if (posicao === 1) return paraInputDatetime(call); // placeholder; backend dispara na entrada
  if (posicao === 5) return paraInputDatetime(new Date(call.getTime() - 60 * 60000));
  if (posicao === 6) return paraInputDatetime(new Date(call.getTime() - 30 * 60000));
  const naCall = POSICOES_NA_CALL.get(posicao);
  if (naCall !== undefined) return paraInputDatetime(new Date(call.getTime() - naCall));
  if (posicao === 4) {
    const m4 = m4PelaRegraNova(call, opcoes);
    if (m4) return paraInputDatetime(new Date(m4));
    // Relógio de Brasília, nunca o do navegador (QA 05/11/2026): mesma conta
    // de `brutoM4`/backend `_bruto_m4` ("call até 10:00 → 07:30, senão 08:30").
    const local = partesBR(call.getTime());
    const [h, min] = local.hora * 60 + local.minuto <= 600 ? [7, 30] : [8, 30];
    return paraInputDatetime(new Date(noDia(local.dia, h, min)));
  }
  return null;
}

/** Macro 4 pela regra nova (ISO), ou null quando o privado não sai ou a regra a deixa de fora. */
export function m4PelaRegraNova(
  call: Date,
  opcoes?: { horarioPrivadoDia?: string | null; agora?: Date },
): string | null {
  if (!opcoes?.horarioPrivadoDia) return null;
  const plano = planejar({
    agora: opcoes.agora ?? new Date(),
    dataHoraCall: call,
    posicoes: [4, 5, 6],
    horarioPrivadoDia: opcoes.horarioPrivadoDia,
  });
  const m4 = plano.find((m) => m.posicao === 4);
  return m4 && m4.incluida ? m4.previsto_para : null;
}

export const FASE_LABEL: Record<string, string> = {
  aquecimento: "Aquecimento",
  vespera: "Véspera",
  dia_call: "Dia da call",
  anti_no_show: "Anti-no-show",
  pos_call: "Pós-call",
};
