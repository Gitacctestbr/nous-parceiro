/**
 * Formatação de número e data/hora, compartilhada pelas telas.
 *
 * Por que existe (2026-07-31): essas funções viviam copiadas em 4 arquivos
 * (NewCallPage, RetroativaPage, CloserPicker, CallDetailPage). Quando nasceu a
 * tela de EDITAR call, a 5ª cópia ia divergir das outras com o tempo, e
 * divergência de formatação de horário nessa tela significa mensagem saindo na
 * hora errada. Uma fonte só.
 */

export function soDigitos(s: string): string {
  return s.replace(/\D/g, "");
}

/** Máximo de dígitos que o formato de exibição comporta (+55 (11) 99999-9999). */
export const MAX_DIGITOS = 13;

export function formatarNumeroDisplay(s: string): string {
  const d = soDigitos(s);
  if (d.length === 0) return "";
  if (d.length <= 2) return `+${d}`;
  if (d.length <= 4) return `+${d.slice(0, 2)} (${d.slice(2)}`;
  if (d.length <= 9) return `+${d.slice(0, 2)} (${d.slice(2, 4)}) ${d.slice(4)}`;
  return `+${d.slice(0, 2)} (${d.slice(2, 4)}) ${d.slice(4, 9)}-${d.slice(9, 13)}`;
}

/** Date → string aceita por <input type="datetime-local"> (local, sem timezone). */
export function paraInputDatetime(d: Date): string {
  const pad = (n: number) => n.toString().padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** ISO (UTC) → string aceita por <input type="datetime-local">. */
export function isoParaDatetimeLocal(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return paraInputDatetime(d);
}

/**
 * Date/ISO → "15h" ou "15h30". Regra de texto do gestor (22/10/2026): hora
 * visível nunca leva dois-pontos. Usada nos blocos novos (lembretes no privado,
 * regra das macros); as telas antigas seguem com `formatarHorarioPrevisto`.
 */
export function formatarHora(valor: string | Date): string {
  const d = new Date(valor);
  const min = d.getMinutes();
  return min === 0 ? `${d.getHours()}h` : `${d.getHours()}h${String(min).padStart(2, "0")}`;
}

/** ISO → "27/10 às 15h30" (sem dois-pontos), ou aviso quando não há horário. */
export function formatarDiaHora(iso: string | null): string {
  if (!iso) return "sem horário definido";
  const d = new Date(iso);
  const dia = d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  return `${dia} às ${formatarHora(d)}`;
}

/** ISO → "06/08 às 14:30" (ou aviso quando não há horário). */
export function formatarHorarioPrevisto(iso: string | null): string {
  if (!iso) return "sem horário definido";
  const d = new Date(iso);
  const dia = d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  const hora = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return `${dia} às ${hora}`;
}

const HOST_COM_PONTO = /^https?:\/\/[^/?#\s.@]+(\.[^/?#\s.@]+)+([/?#]\S*)?$/i;

/** O texto já é um link de reunião aceitável (http ou https, endereço com ponto)? */
export function linkValido(valor: string): boolean {
  return HOST_COM_PONTO.test(valor.trim());
}

/**
 * Completa o "https://" quando a pessoa cola só "meet.google.com/abc".
 * Link que já traz esquema (http://, https://) fica como veio; vazio fica vazio.
 * Também salva os tropeços comuns: convite inteiro colado (pega só o link de
 * dentro, sem a pontuação do fim da frase), "https:/x" ou "https//x" torto.
 *
 * O que NÃO parece link (sem ponto no endereço: "a combinar", "zoom") volta
 * como veio, pra tela avisar: completar "https://" nisso fabricaria um link
 * falso que a macro mandaria pro lead.
 *
 * Espelho de `normalizar_link_call` em `backend/app/schemas/call.py`. Mudou
 * aqui, mude lá.
 */
export function normalizarLink(valor: string): string {
  const bruto = valor.trim();
  if (!bruto) return "";
  let candidato: string;
  const dentro = bruto.match(/https?:\/\/\S+/i);
  if (dentro) {
    candidato = dentro[0];
    // Só corta pontuação quando o link veio de DENTRO de uma frase.
    if (candidato !== bruto) candidato = candidato.replace(/[.,;:!?)\]}>"']+$/, "");
  } else {
    if (bruto.split(/\s+/).length > 1) return bruto;
    const torto = bruto.match(/^(https?)(?::\/{0,2}|\/\/)(.+)$/i);
    if (torto) candidato = `${torto[1].toLowerCase()}://${torto[2].replace(/^\/+/, "")}`;
    else if (/^[a-z][a-z0-9+.-]*:\/\//i.test(bruto)) candidato = bruto;
    else candidato = `https://${bruto.replace(/^\/+/, "")}`;
  }
  return HOST_COM_PONTO.test(candidato) ? candidato : bruto;
}

export const LINK_INVALIDO =
  "O link da call não parece um endereço de reunião. Cole o link do Meet ou do Zoom (ex. meet.google.com/abc-defg-hij) ou deixe em branco.";
