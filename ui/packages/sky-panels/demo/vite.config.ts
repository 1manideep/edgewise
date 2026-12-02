import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The demo page: `npm run demo` in packages/sky-panels.
export default defineConfig({
  plugins: [react()],
  server: { port: 8903, strictPort: true },
});
