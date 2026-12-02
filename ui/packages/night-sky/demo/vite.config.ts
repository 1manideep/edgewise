import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The demo page: `npm run demo` in packages/night-sky.
export default defineConfig({
  plugins: [react()],
  server: { port: 8762, strictPort: true },
});
