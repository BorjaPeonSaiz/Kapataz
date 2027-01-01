import type { Browser, BrowserContext, Page } from "@playwright/test";
import { SCALE } from "./studio";

export const SUPPORT_URL = "http://127.0.0.1:8011";

export const LAUNCH = {
  // Las fechas, en el formato de España: los campos usan el idioma del navegador.
  env: { ...process.env, LANGUAGE: "es" } as Record<string, string>,
  args: [
    "--lang=es-ES",
    `--force-device-scale-factor=${SCALE}`,
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    "--use-file-for-fake-audio-capture=/video/voice/3.dictado.wav%noloop",
  ],
};

export async function newPage(from: BrowserContext, errors: string[]): Promise<Page> {
  const opened = await from.newPage();
  const now = (await (await from.request.get(`${SUPPORT_URL}/now`)).json()) as string;
  await opened.clock.setSystemTime(new Date(now));
  await opened.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, "canShare", { value: undefined });
    // Provisional: sin esto, los textos para lector de pantalla del chat alargan la página y dejan
    // un hueco debajo (ChatView.vue, `main` sin `relative`). Se quita cuando se arregle en la app.
    const style = new CSSStyleSheet();
    style.replaceSync("#contenido { position: relative }");
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, style];
  });
  opened.on("pageerror", (error) => errors.push(error.message));
  return opened;
}

export const newContext = (browser: Browser, options: Parameters<Browser["newContext"]>[0]) =>
  browser.newContext({
    baseURL: "http://127.0.0.1:8010",
    deviceScaleFactor: SCALE,
    locale: "es-ES",
    permissions: ["microphone"],
    timezoneId: "Europe/Madrid",
    ...options,
  });
