import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const here = (path: string): string => fileURLToPath(new URL(path, import.meta.url));

// A static site: every path is relative, so the folder works from any GitHub Pages path
// (https://<user>.github.io/<repo>/) or from a plain file server.
//
// The sky is the night-sky package from ../ui/packages/night-sky, used from source like the main UI does.
// Its React, React DOM and d3-force come from this folder's node_modules, so the explorer builds with
// nothing installed outside it.
export default defineConfig({
  base: "./",
  resolve: {
    alias: { "@manideep/night-sky": here("../ui/packages/night-sky/src/index.ts") },
    dedupe: ["react", "react-dom", "d3-force"],
  },
  oxc: { jsx: { runtime: "automatic" } },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    assetsDir: "assets",
    sourcemap: false,
    target: "es2022",
  },
  worker: { format: "es" },
  server: { port: 8830, strictPort: true, fs: { allow: [here(".."), here(".")] } },
  preview: { port: 8831, strictPort: true },
});
