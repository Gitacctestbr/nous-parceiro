/**
 * Fundo ambiente do MONO: canvas cinza frio com 3 formas orgânicas
 * brancas/cinza desfocadas derivando devagar (ciclos de 44 a 66s, defasados).
 * Puramente decorativo: fixed, sem clique, escondido de leitor de tela.
 * reduced-motion: as formas ficam paradas (regra no index.css).
 */
export function AmbientBackground() {
  return (
    <div className="ambient" aria-hidden="true">
      <div
        className="ambient-shape ambient-shape-a"
        style={{
          width: "46vw",
          height: "46vw",
          minWidth: 360,
          minHeight: 360,
          top: "-14vw",
          left: "-10vw",
          background: "radial-gradient(circle at 35% 35%, #ffffff 0%, rgba(255,255,255,0.85) 40%, rgba(255,255,255,0) 72%)",
        }}
      />
      <div
        className="ambient-shape ambient-shape-b"
        style={{
          width: "38vw",
          height: "30vw",
          minWidth: 300,
          minHeight: 240,
          top: "34vh",
          right: "-8vw",
          borderRadius: "46% 54% 60% 40% / 52% 44% 56% 48%",
          background: "radial-gradient(circle at 40% 40%, #ffffff 0%, rgba(214,214,218,0.9) 46%, rgba(214,214,218,0) 74%)",
        }}
      />
      <div
        className="ambient-shape ambient-shape-c"
        style={{
          width: "30vw",
          height: "30vw",
          minWidth: 260,
          minHeight: 260,
          bottom: "-12vw",
          left: "28vw",
          borderRadius: "58% 42% 48% 52% / 46% 58% 42% 54%",
          background: "radial-gradient(circle at 50% 30%, rgba(255,255,255,0.95) 0%, rgba(200,200,205,0.7) 50%, rgba(200,200,205,0) 76%)",
        }}
      />
    </div>
  );
}
