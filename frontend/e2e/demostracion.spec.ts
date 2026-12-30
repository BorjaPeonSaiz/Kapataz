import { expect, logIn, pickFromMenu, test } from "./support";

test("cargar los datos de ejemplo desde el chat vacío, entrar y vaciarlos req('RF-CF-04') req('RN-10')", async ({
  page,
  emptyAccount,
}) => {
  await page.goto("/acceso");
  await logIn(page, emptyAccount);
  await page.getByRole("button", { name: "Probar con datos de ejemplo" }).click();
  const load = page.getByRole("dialog", { name: "Probar con datos de ejemplo" });
  await load.getByRole("radio", { name: "Albañil" }).check();
  await load.getByRole("button", { name: "Preparar y entrar" }).click();

  const band = page.getByTestId("demo-band");
  await expect(band).toBeVisible({ timeout: 20_000 });
  await page.getByRole("link", { name: "Facturas", exact: true }).click();
  await expect(page.getByText("FK-2026-0004")).toBeVisible();

  await band.getByRole("button", { name: "Vaciar datos de ejemplo" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Vaciar", exact: true }).click();
  await expect(band).toBeHidden();

  // En la cuenta propia no ha entrado nada, y se puede volver a cargar.
  await page.getByRole("link", { name: "Facturas", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Todavía no tienes facturas" })).toBeVisible();
  await expect(page.getByText("FK-2026-0004")).toBeHidden();
  await pickFromMenu(page, "Probar con datos de ejemplo");
  await expect(page.getByRole("dialog").getByRole("radio", { name: "Electricista" })).toBeVisible();
});
