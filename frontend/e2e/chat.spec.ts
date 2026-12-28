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
