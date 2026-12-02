import { useEffect, type ReactNode } from "react";
import { X } from "lucide-react";

interface Props {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  size?: "md" | "lg";
  /** Clique no overlay NÃO fecha (ex.: lista longa carregando). X e Esc seguem fechando. */
  travarOverlay?: boolean;
}

/**
 * Modal padrão do Nous (redesign MONO out/2026):
 * - overlay canvas translúcido com blur leve (vidro fosco da referência)
 * - painel branco (.card) com raio --r-panel
 * - entrada 200ms animando só transform/opacity (keyframes no index.css)
 * - reduced-motion coberto pela regra global do index.css
 */
export function Modal({ open, onClose, title, children, size = "lg", travarOverlay = false }: Props) {
  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center px-4"
      style={{
        backgroundColor: "rgba(232, 232, 234, 0.62)",
        WebkitBackdropFilter: "blur(10px)",
        backdropFilter: "blur(10px)",
        animation: "nous-overlay-in 200ms ease-out both",
      }}
      onClick={travarOverlay ? undefined : onClose}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div
        className={`card max-h-[90vh] w-full overflow-y-auto p-6 ${
          size === "md" ? "max-w-md" : "max-w-2xl"
        }`}
        style={{
          borderRadius: "var(--r-panel)",
          boxShadow: "0 30px 80px -30px rgba(10, 10, 10, 0.35)",
          animation: "nous-modal-in 200ms cubic-bezier(.22,.61,.36,1) both",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between gap-4">
          <h2
            className="min-w-0 truncate text-xl font-normal tracking-tight"
            style={{ color: "var(--text-1)" }}
          >
            {title}
          </h2>
          <button onClick={onClose} className="icon-btn icon-btn-light" aria-label="Fechar">
            <X size={18} strokeWidth={1.75} aria-hidden />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
