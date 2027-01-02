import { expect, logIn, test } from "./support";

type Supplier = { id: string; name: string };
type Detail = Supplier & { purchase_count: number };

test("corregir un proveedor, fusionarlo con otro y ver juntas sus compras req('RF-CM-02')", async ({
  page,
  emptyAccount,
}) => {
  // Trae compras, que la cuenta precargada de `account` no tiene.
  await page.goto("/acceso");
  await logIn(page, emptyAccount);
  await page.getByRole("button", { name: "Probar con datos de ejemplo" }).click();
  const load = page.getByRole("dialog", { name: "Probar con datos de ejemplo" });
  await load.getByRole("radio", { name: "Electricista" }).check();
  await load.getByRole("button", { name: "Preparar y entrar" }).click();
  await expect(page.getByTestId("demo-band")).toBeVisible({ timeout: 20_000 });
  const response = await page.request.get("/api/suppliers");
  const { items } = (await response.json()) as { items: Supplier[] };
  const [kept, absorbed] = items as [Supplier, Supplier];
  const purchasesOf = async (id: string) => {
    const detail = (await (await page.request.get(`/api/suppliers/${id}`)).json()) as Detail;
    return detail.purchase_count;
  };
  const moved = await purchasesOf(absorbed.id);
  const together = (await purchasesOf(kept.id)) + moved;
  expect(moved).toBeGreaterThan(0);

  await page.goto("/compras");
  await page.getByRole("link", { name: "Proveedores" }).click();
  await expect(page.getByTestId("supplier-row")).toHaveCount(items.length);
  await page.getByRole("link", { name: kept.name }).click();
  await expect(page.getByRole("heading", { name: kept.name })).toBeVisible();

  await page.getByRole("button", { name: "Corregir datos" }).click();
  const edit = page.getByRole("dialog", { name: "Datos del proveedor" });
  await edit.getByLabel("Nombre").fill("Almacén corregido");
  await edit.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByRole("heading", { name: "Almacén corregido" })).toBeFocused();

  await page.getByRole("button", { name: "Fusionar con otro" }).click();
  const merge = page.getByRole("dialog", { name: "Fusionar proveedores" });
  await merge.getByRole("combobox", { name: "El otro proveedor" }).fill(absorbed.name);
  await merge.getByRole("option", { name: absorbed.name }).click();
  await expect(merge.getByRole("radio")).toHaveCount(2);
  await expect(merge.getByTestId("merge-summary")).toContainText(`«${absorbed.name}» se borrará`);
  // Ni la hoja ni la ficha desbordan a lo ancho, tampoco a 360 px.
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
  ).toBeLessThanOrEqual(0);
  await merge.getByRole("button", { name: "Fusionar" }).click();
  await expect(page.getByText("Proveedores fusionados en «Almacén corregido».")).toBeVisible();

  const left = (await (await page.request.get("/api/suppliers")).json()) as { items: Supplier[] };
  expect(left.items.map((s) => s.id)).not.toContain(absorbed.id);
  expect(await purchasesOf(kept.id)).toBe(together);
  await page.getByRole("link", { name: "Ver sus compras" }).click();
  const cards = page.getByTestId("purchase-card");
  await expect(cards.first()).toContainText("Almacén corregido");
});
