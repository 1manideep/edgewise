import { defineConfig } from "vite";

// A static site: every path is relative, so the folder works from any GitHub Pages path
// (https://<user>.github.io/<repo>/) or from a plain file server.
export default defineConfig({
  base: "./",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    assetsDir: "assets",
    sourcemap: false,
    target: "es2022",
  },
  worker: { format: "es" },
  server: { port: 8830, strictPort: true },
  preview: { port: 8831, strictPort: true },
});
