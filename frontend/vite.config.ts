import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    vue(),
    // El service worker (ADR-027): guarda solo los ficheros del build. Sin ninguna regla para la
    // API, sus peticiones no pasan por él. El manifiesto es el de public/ y el registro, el de
    // src/features/pwa/updates.ts.
    VitePWA({
      registerType: "prompt",
      injectRegister: false,
      manifest: false,
      workbox: {
        globPatterns: ["**/*.{html,js,mjs,css,woff2,svg,png,webmanifest}"],
        navigateFallback: "/index.html",
        // `/docs` solo existe en local.
        navigateFallbackDenylist: [/^\/(api|plataforma|docs)([/?]|$)/],
        inlineWorkboxRuntime: true,
      },
    }),
  ],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
  },
  build: {
    outDir: "../backend/src/kapataz/static",
    emptyOutDir: true,
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts"],
    setupFiles: ["src/test/setup.ts"],
  },
});
