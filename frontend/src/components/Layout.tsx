import { useEffect, useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  LayoutDashboard,
  MessageSquareText,
  Phone,
  Smartphone,
} from "lucide-react";
import { AgenteStatusBadge } from "@/components/AgenteStatusBadge";
import { AmbientBackground } from "@/components/AmbientBackground";
import { ChipOfflineBanner } from "@/components/ChipOfflineBanner";
import { NousLogo } from "@/components/NousLogo";
import { WhatsappStatusBadge } from "@/components/WhatsappStatusBadge";

interface Props {
  children: ReactNode;
}

// `disabled?` continua no tipo: e o padrao pra item "em breve" (badge cinza).
// `destaque?` = pill VERMELHA sempre (.nav-pill-alerta), ativa ou nao. Fica logo
// depois de Calls pra aparecer sem rolar nas pills do celular (375px).
const NAV: {
  to: string;
  label: string;
  icon: typeof Phone;
  disabled?: boolean;
  destaque?: boolean;
}[] = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/calls", label: "Calls", icon: Phone },
  { to: "/macros", label: "Macros", icon: MessageSquareText },
  { to: "/conexao", label: "Conexão", icon: Smartphone },
];

/** Item de nav: pill com ícone + rótulo; ativo = pill PRETA (referência MONO). */
function NavItem({
  item,
  vertical = false,
}: {
  item: (typeof NAV)[number];
  vertical?: boolean;
}) {
  const largura = vertical ? "w-full" : "shrink-0";
  if (item.disabled) {
    return (
      <span className={`nav-pill ${largura} cursor-not-allowed opacity-60`} title="Em breve">
        <item.icon size={vertical ? 18 : 15} strokeWidth={1.6} aria-hidden />
        {item.label}
        <span className="badge bg-ink-800 text-ink-400">breve</span>
      </span>
    );
  }
  return (
    <NavLink
      to={item.to}
      className={({ isActive }) =>
        `nav-pill ${largura} ${vertical ? "py-3" : ""} ${item.destaque ? "nav-pill-alerta" : ""} ${
          isActive ? "nav-pill-active" : ""
        }`
      }
    >
      <item.icon size={vertical ? 18 : 15} strokeWidth={1.6} aria-hidden />
      {item.label}
    </NavLink>
  );
}

function Badges() {
  return (
    <>
      <WhatsappStatusBadge />
      <AgenteStatusBadge />
    </>
  );
}

export function Layout({ children }: Props) {
  // Badges montados UMA vez: as duas copias (topo mobile e topo desktop)
  // escondidas por CSS faziam o poll de status rodar em dobro.
  const [desktop, setDesktop] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches,
  );
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const on = () => setDesktop(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return (
    <div className="relative min-h-full">
      <AmbientBackground />

      <div className="relative z-[1] min-h-full lg:p-5">
        <div className="relative lg:min-h-[calc(100vh-40px)]">
          {/* Moldura de vidro fosco como CAMADA irmã (não ancestral do conteúdo):
              backdrop-filter num ancestral viraria containing block e prenderia
              os modais position:fixed dentro da moldura. */}
          <div className="frame pointer-events-none absolute inset-0 hidden lg:block" aria-hidden />

          <div className="relative flex flex-col lg:flex-row lg:gap-5 lg:p-5">
            {/* Sidebar branca (>=1024px) */}
            <aside
              className="sidebar hidden w-[228px] shrink-0 flex-col px-4 pb-5 pt-7 lg:sticky lg:top-10 lg:flex lg:h-[calc(100vh-80px)]"
              aria-label="Nous"
            >
              <div className="px-2">
                <NousLogo wordmark size={30} />
              </div>
              <nav className="mt-12 flex flex-col gap-1.5" aria-label="Navegação principal">
                {NAV.map((item) => (
                  <NavItem key={item.to} item={item} vertical />
                ))}
              </nav>
              <div className="mt-auto px-2">
                <span className="label">pré-call</span>
                <p className="mt-1 text-xs" style={{ color: "var(--text-3)" }}>
                  Automação de WhatsApp
                </p>
              </div>
            </aside>

            {/* Barra superior (<1024px): logo + badges, nav em pills roláveis */}
            <header
              className="sticky top-0 z-20 lg:hidden"
              style={{
                background: "rgba(232, 232, 234, 0.82)",
                WebkitBackdropFilter: "blur(18px)",
                backdropFilter: "blur(18px)",
                borderBottom: "1px solid var(--border-1)",
              }}
            >
              <div className="flex items-center gap-3 px-4 pt-3 sm:px-6">
                <div className="shrink-0" aria-label="Nous">
                  <NousLogo wordmark size={26} />
                </div>
                <div className="no-scrollbar ml-auto flex min-w-0 items-center gap-2 overflow-x-auto py-1">
                  {!desktop && <Badges />}
                </div>
              </div>
              <nav
                className="no-scrollbar flex gap-1.5 overflow-x-auto px-4 pb-3 pt-2 sm:px-6"
                aria-label="Navegação principal"
              >
                {NAV.map((item) => (
                  <NavItem key={item.to} item={item} />
                ))}
              </nav>
            </header>

            {/* Área de conteúdo */}
            <div className="flex min-w-0 flex-1 flex-col">
              <div className="hidden items-center justify-end gap-2 pb-5 lg:flex">
                {desktop && <Badges />}
              </div>
              <main className="flex-1">
                <div className="mx-auto w-full max-w-[1240px] px-4 py-6 sm:px-6 lg:px-2 lg:py-0">
                  <ChipOfflineBanner />
                  {children}
                </div>
              </main>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
