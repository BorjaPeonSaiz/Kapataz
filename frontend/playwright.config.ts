import { defineConfig, devices } from "@playwright/test";

// Pruebas de navegador contra la app servida por FastAPI, con la IA simulada (ADR-013, ADR-027).
// En local, Playwright arranca `backend/tests/browser/server.py`, que sirve el último
// `npm run build`; el PostgreSQL desechable, con la skill kapataz-verificar. En el CI, el job
// «imagen» arranca ese mismo servidor dentro de la imagen construida.
const APP_URL = "http://127.0.0.1:8010";

export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  forbidOnly: !!process.env.CI,
  // Sin reintentos: una prueba intermitente se arregla, no se repite hasta que pase.
  retries: 0,
  fullyParallel: true,
  workers: 2,
  reporter: "list",
  use: {
    baseURL: APP_URL,
    locale: "es-ES",
    timezoneId: "Europe/Madrid",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "escritorio", use: { ...devices["Desktop Chrome"] } },
    { name: "movil", use: { ...devices["Pixel 7"], viewport: { width: 360, height: 740 } } },
  ],
  webServer: process.env.CI
    ? undefined
    : {
        command: "uv run python -m tests.browser.server",
        cwd: "../backend",
        url: "http://127.0.0.1:8011/now",
        // Uno que siga abierto llevaría el código de antes: mejor que falle el puerto.
        reuseExistingServer: false,
        timeout: 60_000,
      },
});
