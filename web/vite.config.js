import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base "./" damit die gebaute UI unter jedem Static-Pfad läuft (FastAPI
// liefert sie aus). Dev-Server proxyt /api an den Backend-Port.
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: {
    port: 5185,
    proxy: {
      "/api": "http://127.0.0.1:8782",
    },
  },
});
