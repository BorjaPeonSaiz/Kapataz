import { expect, test } from "@playwright/test";
import { downloadPdf, logIn, type Account } from "../e2e/support";
import { LAUNCH, newContext, newPage, SUPPORT_URL } from "./stage";
import { Studio } from "./studio";

// El vídeo vertical para redes: planos cortos de la aplicación en el móvil, que monta
// assemble_social.py. Las esperas y los pasos que no se ven quedan entre plano y plano.
test.use({ launchOptions: LAUNCH });

test("vídeo para redes", async ({ browser, request }) => {
  const account = (await (
    await request.post(`${SUPPORT_URL}/accounts?demo=false`)
  ).json()) as Account;
  const errors: string[] = [];
  const phone = await newContext(browser, {
    hasTouch: true,
    isMobile: true,
    viewport: { width: 390, height: 620 },
  });
  const page = await newPage(phone, errors);
  const input = page.getByLabel("Tu mensaje");
  const send = page.getByRole("button", { name: "Enviar" });
  const log = page.getByRole("log");

  await page.goto("/acceso");
  await logIn(page, account);
  await page.getByRole("button", { name: "Probar con datos de ejemplo" }).click();
  const load = page.getByRole("dialog", { name: "Probar con datos de ejemplo" });
  await load.getByRole("radio", { name: "Electricista" }).check();
  await load.getByRole("button", { name: "Preparar y entrar" }).click();
  await expect(page.getByTestId("demo-band")).toBeVisible();
  // La banda ocupa un cuarto de esta pantalla. Lo que dice va en el rótulo fijo del montaje.
  await page.addInitScript(() => {
    const style = new CSSStyleSheet();
    style.replaceSync("[data-testid=demo-band] { display: none }");
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, style];
  });
  await page.goto("/");

  // El aviso de IA sale al dictar por primera vez.
  await page.getByRole("button", { name: "Dictar" }).click();
  await page
    .getByTestId("ai-notice-sheet")
    .getByRole("button", { name: /^Entendido/ })
    .click();
  const recorder = page.getByRole("button", { name: "Parar y transcribir" });
  await page.waitForTimeout(1500);
  if (await recorder.isVisible()) {
    await page.getByRole("button", { name: /^Cancelar|^Descartar/ }).click();
  }
  await page.goto("/");
  await expect(input).toBeVisible();

  // Se graba antes de emitir la factura nueva, que aún no ha vencido.
  let shot = await Studio.start(page, "6");
  await shot.say("s6", async () => {
    await shot.type(input, "¿Quién me debe dinero?");
    await send.click();
  });
  await shot.stop(500);
  await expect(log).toContainText("1062,21 €");
  await shot.show(log.getByText("Te deben"), "start");
  shot = await Studio.start(page, "6b");
  await shot.stop(2600);

  await page.getByRole("button", { name: "Nueva conversación" }).click();
  await page.goto("/");
  // El primer fotograma es la portada: que la pantalla esté ya pintada.
  await expect(page.getByText("Tienes 3 facturas vencidas")).toBeVisible();
  await page.waitForTimeout(800);

  shot = await Studio.start(page, "2");
  await shot.say("s2");
  await page.getByRole("button", { name: "Dictar" }).click();
  await expect(recorder).toBeVisible();
  await shot.sound("3.dictado");
  await shot.stop(0);

  await recorder.click();
  await expect(input).toHaveValue(/presupuesto/i, { timeout: 30_000 });
  const heard = await input.inputValue();
  console.log("Transcrito:", heard);
  // Si Whisper falla una palabra, se corrige antes del plano siguiente.
  await input.fill(heard.replace(/bases de \w+/, "bases de enchufe"));
  shot = await Studio.start(page, "2b");
  await shot.pause(900);
  await send.click();
  await shot.stop(700);
  const card = page.getByTestId("proposal-card");
  await expect(card.getByTestId("proposal-total")).toHaveText("607,00 €");
  await shot.show(card, "start");

  shot = await Studio.start(page, "3");
  await shot.say("s3", async () => {
    await shot.pause(1200);
    await shot.show(card.getByTestId("proposal-total"), "end");
  });
  await shot.stop(0);

  const confirm = card.getByRole("button", { name: "Confirmar" });
  await shot.show(confirm);
  shot = await Studio.start(page, "4");
  await shot.say("s4", async () => {
    await shot.pause(1300);
    await confirm.click();
    await expect(card.getByRole("link", { name: "Abrir el presupuesto" })).toBeVisible();
  });
  await shot.stop(200);

  // El presupuesto se completa, se envía y se acepta fuera de plano.
  await card.getByRole("link", { name: "Abrir el presupuesto" }).click();
  await page.getByRole("radio", { name: /^Empresa o profesional/ }).check();
  await page.getByTestId("save-draft").click();
  await expect(page.getByTestId("save-draft")).toHaveText("Guardado");
  const quote = page.url();
  await page.getByRole("link", { name: "Vista previa" }).click();
  await page.getByRole("button", { name: "Descargar PDF" }).click();
  const sheet = page.getByRole("dialog", { name: "Pasar a «Enviado»" });
  await downloadPdf(page, sheet.getByRole("button", { name: "Descargar PDF" }));
  await expect(page.getByText("Presupuesto marcado como enviado.")).toBeVisible();
  await page.goto(quote);
  await page.getByRole("button", { name: "Marcar aceptado" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Marcar aceptado" }).click();
  await expect(page.getByText("marcado como aceptado")).toBeVisible();
  await page.getByRole("link", { name: "Facturar", exact: true }).click();
  await page.getByRole("radio", { name: /^Todo de una vez/ }).check();

  shot = await Studio.start(page, "5");
  await shot.say("s5", async () => {
    await page.getByRole("button", { name: "Preparar el borrador" }).click();
    await page.getByRole("button", { name: "Revisar y emitir" }).click();
    const issue = page.getByRole("dialog", { name: "Emitir factura" });
    await shot.pause(1000);
    await issue.getByRole("button", { name: "Emitir factura FK-2026-0005" }).click();
    await expect(page.getByRole("heading", { name: "Emitida: FK-2026-0005" })).toBeVisible();
    await shot.pause(700);
    await page.getByRole("link", { name: "Ver PDF" }).click();
    await expect(page.getByRole("img", { name: /Vista previa del PDF/ })).toBeVisible();
  });
  await shot.stop(1200);

  await page.goto("/documentos");
  await expect(page.getByRole("button", { name: "Hacer foto" })).toBeVisible();
  shot = await Studio.start(page, "7");
  await shot.say("s7", async () => {
    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: "Hacer foto" }).click();
    await (await chooser).setFiles("/video/photo.jpg");
    await expect(page.getByRole("img", { name: "Hoja 1 de 1" })).toBeVisible();
  });
  await shot.stop(300);
  await page.getByRole("button", { name: "Subir documento" }).click();
  await page.getByRole("button", { name: "Entendido", exact: true }).click();
  const read = page.getByRole("link", { name: /^Abrir Foto/ });
  // La lista puede quedarse en «Aprobados» (ver `toReview` en tour.ts).
  await expect(async () => {
    await page.getByRole("button", { name: "Para revisar" }).click();
    await expect(read).toContainText("Listo para aprobar", { timeout: 1000 });
  }).toPass({ timeout: 40_000 });
  await read.click();
  const number = page.getByLabel("Número", { exact: true });
  await expect(number).toHaveValue("FV25-7718");
  await shot.show(number);
  shot = await Studio.start(page, "7b");
  await shot.pause(900);
  await shot.show(page.getByLabel(/^Total/).last());
  await shot.stop(900);

  await phone.close();
  expect(errors).toEqual([]);
});
