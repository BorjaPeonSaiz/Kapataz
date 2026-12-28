import type { Page } from "@playwright/test";
import { askFirst, downloadPdf, enterDemo, expect, test } from "./support";

/** El que sigue a los presupuestos de ejemplo. */
const NUMBER = "P-2026-0007";

/** Los guardados en el servidor, con la sesión de la página. */
async function quoteNumbers(page: Page): Promise<string[]> {
  const response = await page.request.get("/api/quotes");
  expect(response.ok()).toBe(true);
  const { items } = (await response.json()) as { items: { number: string }[] };
  return items.map((quote) => quote.number);
}

test("pedir un presupuesto al asistente, confirmarlo y enviarlo req('RF-PR-01') req('RF-PR-03') req('RN-04') req('RF-MO-02')", async ({
  page,
  account,
}) => {
  await enterDemo(page, account);
  await askFirst(page, `Presupuesto para ${account.customer}, tres puntos de luz`);

  const card = page.getByTestId("proposal-card");
  await expect(card.getByTestId("proposal-total")).toHaveText("114,00 €");
  await expect(card.getByText("Del catálogo")).toBeVisible();
  expect(await quoteNumbers(page)).not.toContain(NUMBER);
  await card.getByRole("button", { name: "Confirmar" }).click();
  await card.getByRole("link", { name: "Abrir el presupuesto" }).click();
  await expect(page.getByRole("heading", { name: NUMBER })).toBeVisible();
  expect(await quoteNumbers(page)).toContain(NUMBER);

  // Hasta saber para quién es la obra no hay IVA.
  const totals = page.getByRole("complementary");
  await expect(totals).toContainText("IVA pendiente");
  await page.getByRole("radio", { name: /^Particular/ }).check();
  await page
    .getByRole("radiogroup", { name: "La vivienda se terminó hace más de 2 años" })
    .getByRole("radio", { name: "Sí" })
    .check();
  await expect(totals).toContainText("125,40 €");

  await page.getByRole("link", { name: "Vista previa" }).click();
  await expect(page.getByRole("img", { name: /Vista previa del PDF/ })).toBeVisible();
  await page.getByRole("button", { name: "Descargar PDF" }).click();
  const send = page.getByRole("dialog", { name: "Pasar a «Enviado»" });
  await expect(send.getByTestId("send-summary")).toContainText("125,40 €");
  const name = await downloadPdf(page, send.getByRole("button", { name: "Descargar PDF" }));
  expect(name).toBe(`${NUMBER}.pdf`);
  await expect(page.getByText("Presupuesto marcado como enviado.")).toBeVisible();
});
