import { randomUUID } from "node:crypto";
import { emailedLink, expect, logIn, pickFromMenu, secondFactorCode, test } from "./support";

test("registrarse, confirmar el correo, entrar y salir req('RF-AC-01') req('RF-MO-02')", async ({
  page,
  request,
}) => {
  const person = { email: `${randomUUID()}@example.com`, password: "caballo-grapa-bateria" };

  await page.goto("/");
  await page.getByRole("link", { name: "Crear una cuenta" }).click();
  await expect(page.getByRole("heading", { name: "Crea tu cuenta" })).toBeVisible();
  await page.getByLabel("Correo electrónico").fill(person.email);
  await page.getByLabel("Contraseña").fill(person.password);
  await page.getByRole("button", { name: "Crear cuenta" }).click();
  await expect(page.getByText("te hemos enviado un enlace para confirmarlo")).toBeVisible();

  await page.goto(await emailedLink(request, person.email));
  await page.getByLabel("Contraseña").fill(person.password);
  await page.getByRole("button", { name: "Confirmar" }).click();
  await expect(page.getByText("Correo confirmado. Ya puedes entrar.")).toBeVisible();
  await page.getByRole("link", { name: "Entrar" }).click();

  await logIn(page, { ...person, password: "otra-que-no-es" });
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL("/acceso");

  await logIn(page, person);
  await expect(page.getByRole("heading", { name: "Asistente" })).toBeVisible();

  await pickFromMenu(page, "Cerrar sesión");
  await expect(page.getByRole("heading", { name: "Entra en Kapataz" })).toBeVisible();
  await page.goto("/facturas");
  await expect(page).toHaveURL("/acceso");
});

test("activar la verificación, entrar con un código y cerrar otra sesión req('RF-AC-02') req('RF-AC-04')", async ({
  account,
  browser,
  isMobile,
  page,
  request,
}) => {
  const openSecurity = async () => {
    await page.goto("/ajustes/seguridad");
    await expect(page.getByRole("heading", { name: "Sesiones abiertas" })).toBeVisible();
  };
  await page.goto("/acceso");
  await logIn(page, account);
  await expect(page.getByRole("heading", { name: "Asistente" })).toBeVisible();

  await openSecurity();
  await page.getByRole("button", { name: "Activar" }).click();
  if (isMobile) {
    await expect(page.getByRole("link", { name: "Abrir en mi app de códigos" })).toBeVisible();
    await page.getByRole("button", { name: "Ver el código QR" }).click();
  }
  await expect(page.getByRole("img", { name: "Código QR para tu app de códigos" })).toBeVisible();
  const secret = (await page.getByTestId("second-factor-key").innerText()).replaceAll(" ", "");
  const used = await secondFactorCode(request, secret);
  await page.getByLabel("Contraseña", { exact: true }).fill(account.password);
  await page.getByLabel("Código de 6 cifras").fill(used);
  await page.getByRole("button", { name: "Activar" }).click();
  await expect(page.getByText("Guarda tus códigos de recuperación")).toBeVisible();
  const [recovery] = await page.getByText(/^[A-Z0-9]{5}-[A-Z0-9]{5}$/).allInnerTexts();
  // Sin guardarlos no se sale: no se vuelven a enseñar.
  await page.getByRole("link", { name: "Facturas" }).click();
  await expect(page.getByText("Guárdalos antes de salir y marca la casilla")).toBeVisible();
  await expect(page).toHaveURL("/ajustes/seguridad");
  await page.getByLabel("Los he guardado").check();
  await page.getByRole("button", { name: "Terminar" }).click();
  await expect(page.getByText("Te quedan 10 códigos de recuperación.")).toBeVisible();

  // Otro dispositivo: la contraseña no basta, y el código ya usado no vale.
  const other = await (await browser.newContext()).newPage();
  await other.goto(new URL("/acceso", page.url()).href);
  await logIn(other, account);
  await other.getByLabel("Código de 6 cifras").fill(used);
  await other.getByRole("button", { name: "Entrar" }).click();
  await expect(other.getByText("Ese código no es correcto o ya se ha usado.")).toBeVisible();
  await other.getByRole("button", { name: "Usar un código de recuperación" }).click();
  await other.getByLabel("Código de recuperación").fill(recovery!);
  await other.getByRole("button", { name: "Entrar" }).click();
  await expect(other.getByText("Te quedan 9.")).toBeVisible();
  await other.getByRole("button", { name: "Continuar" }).click();
  await expect(other.getByRole("heading", { name: "Asistente" })).toBeVisible();

  await openSecurity();
  await expect(page.getByText("Te quedan 9 códigos de recuperación.")).toBeVisible();
  await page.getByRole("button", { name: /^Cerrar la sesión de/ }).click();
  await expect(page.getByText("Sesión cerrada.")).toBeVisible();
  await other.goto(new URL("/facturas", page.url()).href);
  await expect(other.getByRole("heading", { name: "Entra en Kapataz" })).toBeVisible();
  await other.context().close();
});

test("con la sesión cerrada desde otro dispositivo, va al acceso y vuelve a la misma página req('RF-AC-02') req('RNF-08') req('RF-MO-02')", async ({
  account,
  browser,
  page,
}) => {
  await page.goto("/acceso");
  await logIn(page, account);
  await expect(page.getByRole("heading", { name: "Asistente" })).toBeVisible();
  await page.goto("/catalogo");
  await expect(page.getByRole("button", { name: "Archivados" })).toBeVisible();

  const other = await (await browser.newContext()).newPage();
  await other.goto(new URL("/acceso", page.url()).href);
  await logIn(other, account);
  await expect(other.getByRole("heading", { name: "Asistente" })).toBeVisible();
  await other.goto(new URL("/ajustes/seguridad", page.url()).href);
  await other.getByRole("button", { name: /^Cerrar la sesión de/ }).click();
  await expect(other.getByText("Sesión cerrada.")).toBeVisible();
  await other.context().close();

  await page.getByRole("button", { name: "Archivados" }).click();
  await expect(page.getByText("Tu sesión se ha cerrado.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Archivados" })).toBeHidden();
  await logIn(page, account);
  await expect(page).toHaveURL("/catalogo");
  await expect(page.getByRole("button", { name: "Archivados" })).toBeVisible();
});
