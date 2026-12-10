import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // The backend routes are unprefixed; proxying avoids needing CORS locally.
      "/agents": "http://localhost:8000",
      "/health": "http://localhost:8000",
    },
  },
});
