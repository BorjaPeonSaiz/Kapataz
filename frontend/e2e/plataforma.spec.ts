import { createAdmin, expect, secondFactorCode, test } from "./support";

const SECTIONS = ["Resumen", "Cuentas", "IA", "Plazos", "Registro", "Soporte", "Cambios"];

// No se tocan aquí el modelo ni el registro: los comparten las pruebas que corren a la vez. La
// dirección de soporte también, pero solo añade un enlace y una línea en los correos.
test("entrar en la zona, recorrerla y cambiar la dirección de soporte req('RF-SA-01') req('RF-SA-06') req('RF-SA-08')", async ({
  page,
  request,
}) => {
  const admin = await createAdmin(request);
  // Con el service worker de la app puesto, la zona sigue siendo su propia página.
  await page.goto("/acceso");
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  const response = await page.goto("/plataforma/cuentas");
  expect(response!.headers()["x-robots-tag"]).toContain("noindex");

  await expect(page.getByRole("heading", { name: "Administración" })).toBeVisible();
  const enter = async (code: string) => {
    await page.getByLabel("Correo electrónico").fill(admin.email);
    await page.getByLabel("Contraseña").fill(admin.password);
    await page.getByLabel("Código de tu app").fill(code);
    await page.getByRole("button", { name: "Entrar" }).click();
  };
  await enter("000000");
  await expect(page.getByText("No se ha podido entrar.")).toBeVisible();
  await enter(await secondFactorCode(request, admin.secret, true));

  for (const section of SECTIONS) {
    await page.getByRole("navigation").getByRole("link", { name: section, exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: section })).toBeVisible();
    await expect(page.getByTestId("skeleton")).toHaveCount(0);
    for (const width of [page.viewportSize()!.width, 320]) {
      const before = page.viewportSize()!;
      await page.setViewportSize({ ...before, width });
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `${section} a ${width} px`).toBe(0);
      await page.setViewportSize(before);
    }
  }

  const address = `soporte-${admin.email}`;
  await page.getByRole("link", { name: "Soporte", exact: true }).click();
  await page.getByLabel("Dirección de soporte").fill(address);
  await page.getByRole("button", { name: "Cambiar" }).click();
  const sheet = page.getByRole("dialog", { name: "Dirección de soporte" });
  await expect(sheet.getByTestId("after")).toHaveText(address);
  await sheet.getByLabel("Código de tu app").fill(await secondFactorCode(request, admin.secret));
  await sheet.getByRole("button", { name: "Hacer el cambio" }).click();
  await expect(page.getByText("Cambiado: Dirección de soporte.")).toBeVisible();

  await page.getByRole("link", { name: "Cambios", exact: true }).click();
  const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name: address }) });
  await expect(row.first()).toContainText(admin.email);

  await page.getByRole("button", { name: "Salir" }).click();
  await expect(page.getByRole("heading", { name: "Administración" })).toBeVisible();
  await page.goto("/plataforma/cuentas");
  await expect(page.getByLabel("Código de tu app")).toBeVisible();
});

test("la app de los clientes no nombra la zona ni la guarda sin conexión req('RF-SA-01')", async ({
  request,
}) => {
  const worker = await (await request.get("/sw.js")).text();
  const files = [...worker.matchAll(/url:\s*"([^"]+)"/g)].map((m) => m[1]!);
  expect(files.length).toBeGreaterThan(20);
  expect(files.filter((f) => f.includes("plataforma"))).toEqual([]);
  for (const file of files.filter((f) => /\.(js|html)$/.test(f))) {
    const body = await (await request.get(`/${file}`)).text();
    expect(body, file).not.toMatch(/plataforma\/|\/plataforma|api\/platform|kapataz_platform/);
  }
});
