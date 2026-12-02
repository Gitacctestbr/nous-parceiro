import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  // Em prod o Nous vive em seudominio.com/nous/. O base vem por env pra
  // nao quebrar o dev local (que continua na raiz). Build de prod:
  //   VITE_BASE_PATH=/nous/ VITE_API_URL=/nous/api npm run build
  base: process.env.VITE_BASE_PATH || "/",
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
