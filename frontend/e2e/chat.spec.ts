import { askFirst, enterDemo, expect, test } from "./support";

test("preguntar cuánto me deben y abrir una de las facturas req('RF-CO-01') req('RF-CO-03') req('RNF-01') req('RF-MO-02')", async ({
  page,
  account,
}) => {
  await enterDemo(page, account);
  await askFirst(page, "¿Cuánto me deben?");

  const log = page.getByRole("log");
  await expect(log.getByText("Estas son las facturas que tienes pendientes")).toBeVisible();
  const source = log.getByRole("link", { name: /^Factura FK-2026-0001/ });
  await expect(source).toBeVisible();

  // La respuesta y sus fuentes siguen ahí al recargar la página.
  await page.reload();
  await source.click();
  await expect(page.getByRole("heading", { name: "FK-2026-0001", level: 1 })).toBeVisible();
});

test("con una conversación larga se desplaza el chat y no la página req('RNF-10') req('RF-MO-02')", async ({
  page,
  account,
}) => {
  await enterDemo(page, account);
  await askFirst(page, "¿Cuánto me deben?");
  const answers = page.getByRole("log").getByText("Estas son las facturas que tienes pendientes");
  await expect(answers).toHaveCount(1);
  await page.getByLabel("Tu mensaje").fill("¿Cuánto me deben ahora?");
  await page.getByRole("button", { name: "Enviar" }).click();
  await expect(answers).toHaveCount(2);

  // Los textos para lector de pantalla alargaban la página y dejaban un hueco debajo del chat.
  const spare = () =>
    page.evaluate(() => ({
      chat: document.querySelector("#contenido")!.scrollHeight > window.innerHeight,
      page: document.documentElement.scrollHeight - window.innerHeight,
    }));
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 480 });
  await expect.poll(spare).toEqual({ chat: true, page: 0 });
});

test("parar una respuesta, volver a una conversación y borrarla req('RF-CO-01') req('RNF-08') req('RF-MO-02')", async ({
  page,
  account,
}) => {
  await enterDemo(page, account);
  const log = page.getByRole("log");
  // Una respuesta que no llega: lo que se prueba es que «Parar» devuelve el chat.
  await page.route("**/api/chat", () => undefined);
  await askFirst(page, "¿Cuánto me deben?");
  await expect(page.getByRole("button", { name: "Enviar" })).toBeHidden();
  // Los primeros 500 ms no corta: sería el segundo toque de un doble clic. En una conversación nueva
  // espera además hasta 2 s a saber cuál es.
  await expect(async () => {
    await page.getByRole("button", { name: "Parar la respuesta" }).click({ timeout: 1_000 });
    await expect(log.getByText("Respuesta interrumpida")).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 10_000 });
  await page.unroute("**/api/chat");

  await page.getByRole("button", { name: "Nueva conversación" }).click();
  await page.getByLabel("Tu mensaje").fill("¿Cuánto me deben ahora?");
  await page.getByRole("button", { name: "Enviar" }).click();
  await expect(log.getByText("Estas son las facturas que tienes pendientes")).toBeVisible();
  await page.getByRole("button", { name: "Nueva conversación" }).click();
  await expect(log.getByText("Estas son las facturas")).toBeHidden();

  await page.getByRole("link", { name: "Conversaciones" }).click();
  await expect(page.getByRole("heading", { name: "Conversaciones", level: 1 })).toBeVisible();
  await page.getByRole("button", { name: /^¿Cuánto me deben ahora\?/ }).click();
  await expect(log.getByText("Estas son las facturas que tienes pendientes")).toBeVisible();
  await expect(log.getByText("Vuelve a preguntarlo para verlos.")).toBeVisible();

  await page.getByRole("link", { name: "Conversaciones" }).click();
  await page.getByRole("button", { name: /^Borrar la conversación/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Borrar" }).click();
  await expect(page.getByText("Conversación borrada.")).toBeVisible();
  await expect(page.getByText("Todavía no has hablado con el asistente")).toBeVisible();
  await page.getByRole("link", { name: "Ir al chat" }).click();
  await expect(page.getByLabel("Tu mensaje")).toBeVisible();
  await expect(log.getByText("¿Cuánto me deben ahora?")).toBeHidden();
});
