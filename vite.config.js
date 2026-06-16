import { defineConfig } from "vite";

const backendTarget = process.env.VITE_API_PROXY_TARGET || "http://127.0.0.1:1009";

export default defineConfig({
  server: {
    host: "0.0.0.0",
    port: 11008,
    strictPort: true,
    proxy: {
      "/api": {
        target: backendTarget,
        changeOrigin: true
      },
      "/healthz": {
        target: backendTarget,
        changeOrigin: true
      }
    }
  },
  preview: {
    host: "0.0.0.0",
    port: 11008,
    strictPort: true
  },
  build: {
    outDir: "dist",
    emptyOutDir: true
  }
});
