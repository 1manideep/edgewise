import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The build goes straight into the Python package, which serves it with `edgewise ui`.
export default defineConfig({
  plugins: [react()],
  base: "/",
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
