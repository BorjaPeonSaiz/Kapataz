import type { Page } from "@playwright/test";
import { askFirst, enterDemo, expect, logIn, pickFromMenu, test } from "./support";

/** Hasta que está activo, la app no abre sin conexión. */
const appIsStored = (page: Page) =>
  page.evaluate(async () => (await navigator.serviceWorker.ready).active?.state);

/** La primera visita se carga sin service worker; desde la segunda, todo pasa por él. */
async function comeBack(page: Page) {
  await appIsStored(page);
  await page.reload();
  await expect.poll(() => page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true);
}

/** Todo lo que el service worker ha guardado: direcciones y contenido. */
const stored = (page: Page) =>
  page.evaluate(async () => {
    const found: { path: string; text: string }[] = [];
    for (const name of await caches.keys()) {
      const cache = await caches.open(name);
      for (const request of await cache.keys()) {
        const text = await (await cache.match(request))!.text();
        found.push({ path: new URL(request.url).pathname, text });
      }
    }
    return found;
  });

/** Un despliegue nuevo, solo para este navegador (backend/tests/browser/server.py). */
async function deployNewVersion(page: Page) {
  await page
    .context()
    .addCookies([{ name: "version-nueva", value: "1", url: new URL(page.url()).origin }]);
  await page.evaluate(async () => (await navigator.serviceWorker.ready).update());
}

test("sin conexión abre, avisa y no deja emitir; al volver, sigue donde estaba req('RF-MO-03')", async ({
  account,
  context,
  page,
}) => {
  await enterDemo(page, account);
  await page.getByRole("link", { name: "Facturas", exact: true }).click();
  await page.getByRole("link", { name: "Nueva factura" }).click();
  await page.getByRole("combobox", { name: "Cliente" }).fill("Tiburcio");
  await page.getByRole("option", { name: account.customer }).click();
  await page.getByLabel("Qué trabajo es").fill("Instalar tres puntos de luz");
  await page.getByRole("button", { name: "Crear borrador" }).click();
  const issue = page.getByRole("button", { name: "Revisar y emitir" });
  await expect(issue).toBeEnabled();
  await appIsStored(page);

  // Con la factura delante: se sigue viendo, pero no se puede emitir.
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET") writes.push(`${r.method()} ${r.url()}`);
  });
  await context.setOffline(true);
  await expect(page.getByText("no guardar ni emitir nada hasta que vuelva")).toBeVisible();
  const height = () =>
    page.evaluate(() => document.documentElement.style.getPropertyValue("--app-notices-h"));
  await expect.poll(async () => parseInt(await height())).toBeGreaterThan(40);
  await expect(issue).toBeDisabled();
  await issue.click({ force: true });
  await page.getByRole("button", { name: "Añadir línea" }).click();
  await page.getByRole("textbox", { name: "Concepto" }).fill("Punto de luz");
  await page.getByRole("textbox", { name: "Cantidad" }).fill("3");
  await page.getByRole("textbox", { name: "Precio sin IVA" }).fill("38");
  await page.getByRole("textbox", { name: "Precio sin IVA" }).blur();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(writes).toEqual([]);

  // Lo escrito no se ha perdido, y se guarda al volver la red.
  await context.setOffline(false);
  await expect(page.getByText("Ya tienes conexión")).toBeVisible();
  await expect(issue).toBeEnabled();
  await expect.poll(() => writes.length).toBeGreaterThan(0);
  await expect(page.getByText("Guardado", { exact: false }).first()).toBeVisible();

  // Cerrada y abierta sin red: abre, y no enseña ningún dato.
  const address = page.url();
  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Sin conexión" })).toBeVisible();
  await expect(page.getByText("Tus datos están en el servidor")).toBeVisible();
  await expect(page.getByRole("button", { name: "Revisar y emitir" })).toHaveCount(0);
  await context.setOffline(false);
  await expect(issue).toBeVisible();
  expect(page.url()).toBe(address);
});

test("en el dispositivo solo queda la app, ni datos ni respuestas de la API req('RF-MO-03')", async ({
  account,
  page,
}) => {
  await enterDemo(page, account);
  await comeBack(page);
  const listed = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/invoices");
  await page.getByRole("link", { name: "Facturas", exact: true }).click();
  const { items } = (await (await listed).json()) as { items: { customer: { name: string } }[] };
  const customer = items[0]!.customer.name;
  await expect(page.getByText(customer).first()).toBeVisible();

  const files = await stored(page);
  expect(files.map((f) => f.path)).toContain("/index.html");
  const app = /^\/(index\.html|theme\.js|manifest\.webmanifest|(assets|icons)\/[^/]+)$/;
  expect(files.filter((f) => !app.test(f.path)).map((f) => f.path)).toEqual([]);
  for (const secret of [account.email, customer]) {
    expect(files.filter((f) => f.text.includes(secret)).map((f) => f.path)).toEqual([]);
  }
  // Una dirección de la API abierta en una pestaña la contesta el servidor, no la app guardada.
  const api = await page.context().newPage();
  const response = await api.goto(new URL("/api/no-existe", page.url()).href);
  expect(response?.status()).toBe(404);
  await api.close();

  // Con la conversación guardada y otra ventana abierta: cerrar sesión limpia las dos.
  const other = await page.context().newPage();
  await other.goto(page.url());
  await expect(other.getByText(customer).first()).toBeVisible();
  await page.getByRole("link", { name: "Chat", exact: true }).click();
  await askFirst(page, "Hola");
  await expect
    .poll(() => page.evaluate(() => sessionStorage.getItem("kapataz.chat")))
    .toContain("Hola");
  await pickFromMenu(page, "Cerrar sesión");
  await expect(page.getByRole("heading", { name: "Entra en Kapataz" })).toBeVisible();
  await expect(other.getByRole("heading", { name: "Entra en Kapataz" })).toBeVisible();
  await expect(other.getByText(customer)).toHaveCount(0);
  // Vue Router deja un objeto vacío: con `scrollBehavior` guardaría ahí las direcciones visitadas.
  const left = await page.evaluate(() => [
    ...Object.entries(localStorage),
    ...Object.entries(sessionStorage).filter(([, value]) => value !== "{}"),
    ...document.cookie.split("; ").filter((c) => c && !c.includes("csrf")),
  ]);
  expect(left).toEqual([]);
});

test("una versión nueva avisa, pregunta y no toca la otra pestaña req('RF-MO-04')", async ({
  account,
  page,
}) => {
  await page.goto("/acceso");
  await logIn(page, account);
  const message = page.getByLabel("Tu mensaje");
  await expect(message).toBeVisible();
  await comeBack(page);
  await message.fill("Presupuesto a medias");
  const other = await page.context().newPage();
  await other.goto(page.url());
  await other.getByLabel("Tu mensaje").fill("Otro a medias");

  await deployNewVersion(page);
  await expect(page.getByText("Hay una versión nueva")).toBeVisible();
  await page.getByRole("button", { name: "Actualizar" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Ahora no" }).click();
  await expect(message).toHaveValue("Presupuesto a medias");

  await page.getByRole("button", { name: "Actualizar" }).click();
  await Promise.all([
    page.waitForEvent("load"),
    page.getByRole("dialog").getByRole("button", { name: "Actualizar" }).click(),
  ]);
  await expect(page.getByRole("heading", { name: "Asistente" })).toBeVisible();
  await expect(page.getByText("Hay una versión nueva")).toHaveCount(0);

  await expect(other.getByLabel("Tu mensaje")).toHaveValue("Otro a medias");
  await expect(other.getByText("Hay una versión nueva")).toBeVisible();
});

test("el navegador la da por instalable, y Ajustes lo ofrece req('RF-MO-01')", async ({
  account,
  page,
}) => {
  await page.goto("/acceso");
  await appIsStored(page);
  const browser = await page.context().newCDPSession(page);
  const { installabilityErrors } = await browser.send("Page.getInstallabilityErrors");
  // El contexto de Playwright es de incógnito, y ahí no se instala nada.
  const errors = installabilityErrors.map((e) => e.errorId).filter((id) => id !== "in-incognito");
  expect(errors).toEqual([]);

  await logIn(page, account);
  await page.evaluate(() => window.dispatchEvent(new Event("beforeinstallprompt")));
  await pickFromMenu(page, "Ajustes");
  await expect(page.getByRole("button", { name: "Instalar", exact: true })).toBeVisible();
});
