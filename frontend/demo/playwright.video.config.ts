import { defineConfig } from "@playwright/test";

// Graba el vídeo de la demo. No es una prueba y el CI no lo lanza: record.sh lo corre en la imagen
// de Playwright, contra `backend/tests/browser/video_server.py`.
export default defineConfig({
  testDir: ".",
  testMatch: process.env.TOUR ?? "tour.ts",
  outputDir: "/video/test-results",
  // Los capítulos comparten la cuenta y lo hecho en los anteriores.
  workers: 1,
  timeout: 240_000,
  expect: { timeout: 15_000 },
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:8010",
    locale: "es-ES",
    timezoneId: "Europe/Madrid",
    actionTimeout: 10_000,
  },
});
