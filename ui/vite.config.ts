import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

// The build goes straight into the Python package, which serves it with `edgewise ui`.
export default defineConfig({
  plugins: [react()],
  base: "/",
  // The night sky is its own package in packages/night-sky, used from source until it is published.
  resolve: {
    alias: {
      "@manideep/night-sky": fileURLToPath(new URL("./packages/night-sky/src/index.ts", import.meta.url)),
      "@manideep/sky-panels": fileURLToPath(new URL("./packages/sky-panels/src/index.ts", import.meta.url)),
    },
  },
  build: {
    outDir: "../src/edgewise/ui_static",
    emptyOutDir: true,
    assetsDir: "assets",
    sourcemap: false,
    chunkSizeWarningLimit: 600,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:7470", changeOrigin: false },
    },
  },
});
