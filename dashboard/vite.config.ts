import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const gatewayTarget = process.env.VITE_GATEWAY_URL || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/admin": {
        target: gatewayTarget,
        changeOrigin: true,
      },
      "/health": {
        target: gatewayTarget,
        changeOrigin: true,
      },
      "/ready": {
        target: gatewayTarget,
        changeOrigin: true,
      },
      "/socket.io": {
        target: gatewayTarget,
        changeOrigin: true,
        ws: true,
      },
    },
  },
});
