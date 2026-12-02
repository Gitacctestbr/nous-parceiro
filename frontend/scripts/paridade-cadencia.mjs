/**
 * Teste de paridade da regra das macros (desenho de 22/10/2026).
 *
 * Por que existe: a regra pela distância mora no backend
 * (`backend/app/services/regra_cadencia.py`) e tem um espelho no frontend
 * (`src/lib/cadencia.ts`). Se os dois divergirem, a tela mostra um horário e a
 * mensagem sai em outro. Este script roda o espelho contra a MESMA tabela de
 * casos que o pytest usa (`backend/tests/fixtures/regra_cadencia_casos.json`),
 * comparando horário pelo INSTANTE e motivo pelo texto exato.
 *
 * O cadencia.ts é carregado pelo próprio Vite do projeto (ssrLoadModule, sem
 * abrir porta), então o alias "@/" e o TypeScript funcionam como no build.
 *
 * Roda em 3 fusos (São Paulo, UTC e Tóquio): a regra é no relógio de Brasília
 * e não pode depender do fuso de quem abre a tela.
 *
 * Uso (de frontend/):  npm run test:paridade
 * Sai com código 1 se qualquer caso falhar.
 */
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const raiz = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const arquivoCasos = path.resolve(raiz, "../backend/tests/fixtures/regra_cadencia_casos.json");
const FUSOS = ["America/Sao_Paulo", "UTC", "Asia/Tokyo"];

// Privado do dia: não há tabela compartilhada com o backend pra este pedaço.
// Casos copiados de backend/tests/test_lembrete_privado_regra.py (CASOS e os
// testes avulsos), só a coluna do lembrete do DIA. [agora, call, esperado]
const CASOS_PRIVADO_DIA = [
  ["2026-10-22T15:00:00-03:00", "2026-10-27T15:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-22T15:00:00-03:00", "2026-10-26T15:00:00-03:00", "2026-10-26T08:00:00-03:00"],
  ["2026-10-22T15:00:00-03:00", "2026-10-25T11:00:00-03:00", "2026-10-25T08:00:00-03:00"],
  ["2026-10-22T15:00:00-03:00", "2026-10-27T09:30:00-03:00", "2026-10-27T07:30:00-03:00"],
  ["2026-10-22T15:00:00-03:00", "2026-10-27T10:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-22T15:00:00-03:00", "2026-10-27T08:30:00-03:00", "2026-10-27T07:15:00-03:00"],
  ["2026-10-25T20:00:00-03:00", "2026-10-27T15:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-26T10:00:00-03:00", "2026-10-27T15:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-26T23:00:00-03:00", "2026-10-27T09:00:00-03:00", "2026-10-27T07:30:00-03:00"],
  ["2026-10-27T07:00:00-03:00", "2026-10-27T15:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-27T09:00:00-03:00", "2026-10-27T15:00:00-03:00", null],
  ["2026-10-22T15:00:00-03:00", "2026-10-27T08:00:00-03:00", null],
  ["2026-10-26T09:00:00-03:00", "2026-10-27T15:00:00-03:00", "2026-10-27T08:00:00-03:00"],
  ["2026-10-26T16:00:00-03:00", "2026-10-26T15:00:00-03:00", null],
];

function instante(valor) {
  return valor === null || valor === undefined ? null : new Date(valor).getTime();
}

function diferencas(esperado, obtido) {
  const erros = [];
  if (!obtido) return [`posição ${esperado.posicao} não veio no plano`];
  const campos = ["incluida", "depende_da_entrada", "motivo"];
  for (const c of campos) {
    if (esperado[c] !== obtido[c]) {
      erros.push(`#${esperado.posicao} ${c} esperado ${JSON.stringify(esperado[c])} veio ${JSON.stringify(obtido[c])}`);
    }
  }
  const naRegra = esperado.na_regra ?? true;
  if (naRegra !== obtido.na_regra) {
    erros.push(`#${esperado.posicao} na_regra esperado ${naRegra} veio ${obtido.na_regra}`);
  }
  if (instante(esperado.previsto_para) !== instante(obtido.previsto_para)) {
    erros.push(`#${esperado.posicao} previsto_para esperado ${esperado.previsto_para} veio ${obtido.previsto_para}`);
  }
  return erros;
}

async function rodarNesteFuso() {
  const tabela = JSON.parse(readFileSync(arquivoCasos, "utf8"));
  const vite = await createServer({
    root: raiz,
    configFile: path.join(raiz, "vite.config.ts"),
    logLevel: "error",
    appType: "custom",
    server: { middlewareMode: true, hmr: false },
  });
  let falhas = 0;
  let total = 0;
  try {
    const { planejar, horarioPrivadoDoDia } = await vite.ssrLoadModule("/src/lib/cadencia.ts");

    for (const caso of tabela.casos) {
      total += 1;
      const e = caso.entrada;
      let erros;
      try {
        const plano = planejar({
          agora: e.agora,
          dataHoraCall: e.data_hora_call,
          posicoes: e.posicoes,
          entrouEm: e.entrou_em,
          horarioPrivadoDia: e.horario_privado_dia,
        });
        erros = caso.esperado.flatMap((esp) => diferencas(esp, plano.find((m) => m.posicao === esp.posicao)));
        if (plano.length !== caso.esperado.length) {
          erros.push(`plano com ${plano.length} linhas, esperado ${caso.esperado.length}`);
        }
      } catch (err) {
        erros = [`quebrou (${err.message})`];
      }
      if (erros.length) {
        falhas += 1;
        console.log(`  FALHOU  ${caso.nome}`);
        erros.forEach((x) => console.log(`          ${x}`));
      } else {
        console.log(`  ok      ${caso.nome}`);
      }
    }

    for (const [agora, call, esperado] of CASOS_PRIVADO_DIA) {
      total += 1;
      const obtido = horarioPrivadoDoDia(call, agora);
      const nome = `privado do dia, call ${call} marcada ${agora}`;
      if (instante(obtido) !== instante(esperado)) {
        falhas += 1;
        console.log(`  FALHOU  ${nome}`);
        console.log(`          esperado ${esperado} veio ${obtido}`);
      } else {
        console.log(`  ok      ${nome}`);
      }
    }
  } finally {
    await vite.close();
  }
  return { falhas, total };
}

if (process.env.PARIDADE_FILHO) {
  const { falhas, total } = await rodarNesteFuso();
  console.log(`  ${total - falhas} passaram, ${falhas} falharam`);
  process.exit(falhas ? 1 : 0);
} else {
  let algumFalhou = false;
  for (const fuso of FUSOS) {
    console.log(`\nFuso do processo ${fuso}`);
    const r = spawnSync(process.execPath, [fileURLToPath(import.meta.url)], {
      cwd: raiz,
      env: { ...process.env, TZ: fuso, PARIDADE_FILHO: "1" },
      stdio: "inherit",
    });
    if (r.status !== 0) algumFalhou = true;
  }
  console.log(algumFalhou ? "\nPARIDADE QUEBRADA" : "\nPARIDADE OK nos 3 fusos");
  process.exit(algumFalhou ? 1 : 0);
}
