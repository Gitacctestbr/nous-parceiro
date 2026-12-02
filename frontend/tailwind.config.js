export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        // Paleta MONO clara (redesign out/2026). Semantica preservada do tema
        // antigo: 100 = texto principal (agora ESCURO), 900 = superficie (agora
        // BRANCA), 950 = fundo do app (canvas). A ponte do index.css repete
        // estes valores pras classes legadas.
        ink: {
          950: "#e8e8ea", // canvas (fundo do app)
          900: "#ffffff", // superficie (cards, sidebar, inputs)
          800: "#f4f4f5", // superficie aninhada / hover
          700: "#e4e4e7", // bordas
          600: "#d4d4d8",
          500: "#c4c4c9", // borda hover
          400: "#8a8a8f", // texto terciario / placeholder
          300: "#5c5c63", // texto secundario
          200: "#2a2a2e",
          100: "#0a0a0a", // texto principal
        },
        // Acento agora e PRETO (nada de cor de marca no MONO)
        accent: {
          DEFAULT: "#0a0a0a",
          light: "#3a3a3f",
          dark: "#000000",
          soft: "#f0f0f1",
        },
        success: "#1f9d55",
        warning: "#c27c0e",
        danger: "#d1344b",
        info: "#0a0a0a",
      },
      fontFamily: {
        display: ['"Manrope"', "ui-sans-serif", "system-ui", "-apple-system", "sans-serif"],
        sans: ['"Manrope"', "ui-sans-serif", "system-ui", "-apple-system", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "monospace"],
      },
      borderRadius: {
        card: "28px",
        panel: "24px",
        frame: "36px",
      },
      boxShadow: {
        soft: "0 1px 2px rgba(10,10,10,0.03), 0 10px 30px -18px rgba(10,10,10,0.12)",
        glow: "0 6px 18px -8px rgba(10,10,10,0.45)",
        "glow-sm": "0 4px 12px -6px rgba(10,10,10,0.35)",
      },
    },
  },
  plugins: [],
};
