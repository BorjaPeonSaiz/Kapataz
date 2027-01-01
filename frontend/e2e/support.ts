import { readFile } from "node:fs/promises";
import {
  expect,
  test as base,
  type APIRequestContext,
  type Locator,
  type Page,
} from "@playwright/test";

/** El puerto de apoyo de `backend/tests/browser/server.py`: el buzón, las cuentas y la hora. */
const SUPPORT_URL = "http://127.0.0.1:8011";

type Credentials = { email: string; password: string };
export type Account = Credentials & { customer: string };

export const test = base.extend<{ account: Account; emptyAccount: Credentials }>({
  page: async ({ page, request }, use) => {
    // La hora del servidor: una propuesta caduca y un cobro no admite un día futuro.
    const now = (await (await request.get(`${SUPPORT_URL}/now`)).json()) as string;
    await page.clock.setSystemTime(new Date(now));
    // El menú de compartir es del sistema y no en todos los equipos lo hay: aquí se descarga.
    await page.addInitScript(() =>
      Object.defineProperty(Navigator.prototype, "canShare", { value: undefined }),
    );
    // Un error de JavaScript o de la política de contenido falla aunque la pantalla se vea bien.
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error" && message.text().includes("Content Security Policy")) {
        errors.push(message.text());
      }
    });
    await use(page);
    expect(errors).toEqual([]);
  },
  // Una cuenta nueva para cada prueba, con los datos de ejemplo cargados.
  account: async ({ request }, use) => {
    const response = await request.post(`${SUPPORT_URL}/accounts`);
    expect(response.ok()).toBe(true);
    await use((await response.json()) as Account);
  },
  // Una cuenta nueva sin nada: los datos de ejemplo se cargan desde la app.
  emptyAccount: async ({ request }, use) => {
    const response = await request.post(`${SUPPORT_URL}/accounts?demo=false`);
    expect(response.ok()).toBe(true);
    await use((await response.json()) as Credentials);
  },
});
export { expect };

/** El enlace del email enviado a esa dirección. Sale por la cola: hay que esperarlo. */
export async function emailedLink(request: APIRequestContext, address: string): Promise<string> {
  let link: string | undefined;
  await expect(async () => {
    const response = await request.get(`${SUPPORT_URL}/emails/${address}`);
    const [email] = (await response.json()) as { body: string }[];
    link = email?.body.match(/https?:\/\/\S+/)?.[0];
    expect(link).toBeTruthy();
  }).toPass({ timeout: 15_000 });
  return link!;
}

/** El código siguiente de la app de códigos, a la hora del servidor; con `current`, el de ahora. */
export async function secondFactorCode(
  request: APIRequestContext,
  secret: string,
  current = false,
) {
  const url = `${SUPPORT_URL}/codes/${secret}?current=${current}`;
  return (await (await request.get(url)).json()) as string;
}

/** Un superadministrador nuevo: solo se crea en el servidor (ADR-031). */
export async function createAdmin(request: APIRequestContext) {
  const response = await request.post(`${SUPPORT_URL}/admins`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as Credentials & { secret: string };
}

export async function logIn(page: Page, { email, password }: Credentials) {
  // El registro y la confirmación llevan las mismas etiquetas: hay que esperar a esta pantalla.
  await expect(page.getByRole("heading", { name: "Entra en Kapataz" })).toBeVisible();
  await page.getByLabel("Correo electrónico").fill(email);
  await page.getByLabel("Contraseña").fill(password);
  await page.getByRole("button", { name: "Entrar" }).click();
}

/** Elige una opción del menú de la cabecera («Cuenta» o «Más», según el ancho). */
export async function pickFromMenu(page: Page, name: string) {
  await page.getByRole("navigation").getByRole("button").click();
  await page.getByRole("menuitem", { name }).click();
}

/** Entra con la cuenta y pasa a su demostración: solo ahí se emiten facturas (RN-13). */
export async function enterDemo(page: Page, account: Account) {
  await page.goto("/acceso");
  await logIn(page, account);
  await pickFromMenu(page, "Demostración");
  await page.getByRole("dialog").getByRole("button", { name: "Entrar en la demostración" }).click();
  await expect(page.getByTestId("demo-band")).toBeVisible();
}

/** Escribe en el chat por primera vez: hasta aceptar el aviso de IA no sale nada (RNF-01). */
export async function askFirst(page: Page, message: string) {
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/api/chat")) sent.push(r.url());
  });
  await page.getByLabel("Tu mensaje").fill(message);
  await page.getByRole("button", { name: "Enviar" }).click();
  await expect(page.getByTestId("ai-notice-sheet")).toContainText(
    "enviamos a Claude, de Anthropic",
  );
  expect(sent).toEqual([]);
  await page.getByRole("button", { name: "Entendido, continuar" }).click();
  await expect.poll(() => sent.length).toBe(1);
}

/** Pulsa el botón, y comprueba que lo descargado es un PDF. Devuelve el nombre del fichero. */
export async function downloadPdf(page: Page, button: Locator): Promise<string> {
  const [download] = await Promise.all([page.waitForEvent("download"), button.click()]);
  const content = await readFile(await download.path());
  expect(content.subarray(0, 5).toString()).toBe("%PDF-");
  return download.suggestedFilename();
}
