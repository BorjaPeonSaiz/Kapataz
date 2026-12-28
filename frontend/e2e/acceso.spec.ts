import { randomUUID } from "node:crypto";
import { emailedLink, expect, logIn, pickFromMenu, test } from "./support";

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
