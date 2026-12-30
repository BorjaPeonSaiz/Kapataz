import { downloadPdf, enterDemo, expect, test } from "./support";

test("hacer una factura, emitirla, cobrarla y descargarla req('RF-FA-01') req('RF-FA-02') req('RF-FA-06') req('RF-MO-02')", async ({
  page,
  account,
}) => {
  await enterDemo(page, account);
  await page.getByRole("link", { name: "Facturas", exact: true }).click();
  await page.getByRole("link", { name: "Nueva factura" }).click();
  await page.getByRole("combobox", { name: "Cliente" }).fill("Tiburcio");
  await page.getByRole("option", { name: account.customer }).click();
  await page.getByLabel("Qué trabajo es").fill("Instalar tres puntos de luz");
  await page.getByRole("button", { name: "Crear borrador" }).click();

  await page.getByRole("radio", { name: "Un particular, en su vivienda" }).check();
  await page.getByRole("radio", { name: "No", exact: true }).check();
  await page.getByRole("button", { name: "Añadir línea" }).click();
  await page.getByRole("textbox", { name: "Concepto" }).fill("Punto de luz");
  await page.getByRole("textbox", { name: "Cantidad" }).fill("3");
  await page.getByRole("textbox", { name: "Precio sin IVA" }).fill("38");
  await expect(page.getByRole("complementary")).toContainText("137,94 €");

  // «Guardar» está a la vista sin bajar hasta el final, y lo confirma.
  await page.evaluate(() => window.scrollTo(0, 0));
  const save = page.getByTestId("save-draft");
  await expect(save).toBeInViewport({ ratio: 1 });
  await save.click();
  await expect(save).toHaveText("Guardado");

  // El número sale al emitir, y es el que sigue a las cuatro facturas de ejemplo.
  await page.getByRole("button", { name: "Revisar y emitir" }).click();
  const issue = page.getByRole("dialog", { name: "Emitir factura" });
  await expect(issue).toContainText("137,94 €");
  await issue.getByRole("button", { name: "Emitir factura FK-2026-0005" }).click();
  await expect(page.getByRole("heading", { name: "Emitida: FK-2026-0005" })).toBeVisible();
  await expect(page.getByText("Quedan 137,94 €")).toBeVisible();

  await page.getByRole("button", { name: "Apuntar cobro" }).click();
  const payment = page.getByRole("dialog", { name: "Apuntar cobro" });
  await payment.getByRole("radio", { name: "Transferencia" }).check();
  await payment.getByRole("button", { name: "Apuntar cobro" }).click();
  await expect(page.getByText("Cobro apuntado. Factura cobrada.")).toBeVisible();

  await page.getByRole("link", { name: "Ver PDF" }).click();
  await expect(page.getByRole("img", { name: /Vista previa del PDF/ })).toBeVisible();
  const name = await downloadPdf(page, page.getByRole("button", { name: "Descargar PDF" }));
  expect(name).toBe("FK-2026-0005.pdf");
});
