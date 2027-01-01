import { fileURLToPath } from "node:url";
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { downloadPdf, pickFromMenu, type Account } from "../e2e/support";
import { LAUNCH, newContext, newPage, SUPPORT_URL } from "./stage";
import { ONLY, Studio } from "./studio";

const REPO = fileURLToPath(new URL("../..", import.meta.url));

// Cada capítulo sigue donde lo dejó el anterior, con la misma cuenta.
test.describe.configure({ mode: "serial" });
test.use({ launchOptions: LAUNCH });

let context: BrowserContext;
let page: Page;
let account: Account;
const errors: string[] = [];

test.beforeAll(async ({ browser, request }) => {
  account = (await (await request.post(`${SUPPORT_URL}/accounts?demo=false`)).json()) as Account;
  context = await newContext(browser, { viewport: { width: 1440, height: 720 } });
  page = await newPage(context, errors);
  await page.goto("/acceso");
});

test.afterAll(async () => {
  await context.close();
  expect(errors).toEqual([]);
});

/** Un capítulo. Al grabar uno suelto, los de después no hacen falta. */
function chapter(name: string, body: (browser: Browser) => Promise<void>) {
  if (Number(ONLY) && Number(name) > Number(ONLY)) return;
  test(`capítulo ${name}`, async ({ browser }) => body(browser));
}

const section = (name: string) =>
  page.getByRole("navigation").getByRole("link", { name, exact: true }).click();
const log = () => page.getByRole("log");
const total = () => page.getByRole("complementary");

async function ask(studio: Studio, text: string) {
  await studio.type(page.getByLabel("Tu mensaje"), text);
  await page.getByRole("button", { name: "Enviar" }).click();
}

async function issue(studio: Studio, number: string) {
  await page.getByRole("button", { name: "Revisar y emitir" }).click();
  const sheet = page.getByRole("dialog", { name: "Emitir factura" });
  await expect(sheet).toContainText("Una vez emitida no se puede modificar ni borrar.");
  await studio.pause(1800);
  await sheet.getByRole("button", { name: `Emitir factura ${number}` }).click();
  await expect(page.getByRole("heading", { name: `Emitida: ${number}` })).toBeVisible();
}

chapter("1", async () => {
  const studio = await Studio.start(page, "1");
  await studio.say("1.1");
  await studio.say("1.2", async () => {
    await studio.type(page.getByLabel("Correo electrónico"), account.email);
    await studio.type(page.getByLabel("Contraseña"), account.password);
    await page.getByRole("button", { name: "Entrar" }).click();
  });
  await studio.say("1.3", async () => {
    await page.getByRole("button", { name: "Probar con datos de ejemplo" }).click();
  });
  const load = page.getByRole("dialog", { name: "Probar con datos de ejemplo" });
  await load.getByRole("radio", { name: "Electricista" }).check();
  await studio.pause(700);
  await load.getByRole("button", { name: "Preparar y entrar" }).click();
  await expect(page.getByTestId("demo-band")).toBeVisible();
  await studio.say("1.4");
  await studio.stop();
});

chapter("2", async () => {
  const studio = await Studio.start(page, "2");
  const input = page.getByLabel("Tu mensaje");
  await studio.say("2.1", () => studio.type(input, "¿Quién me debe dinero?"));
  await page.getByRole("button", { name: "Enviar" }).click();
  const notice = page.getByTestId("ai-notice-sheet");
  await expect(notice).toBeVisible();
  await studio.say("2.2");
  await notice.getByRole("button", { name: "Entendido, continuar" }).click();
  await expect(log()).toContainText(/1062,21 €.*337,70 €.*317,95 €.*406,56 €/);
  await studio.show(log().getByText("Te deben").last(), "start");
  await studio.say("2.3");
  const how = log().getByText("Cómo lo he calculado").last();
  await studio.show(how);
  await studio.say("2.4", async () => {
    await how.click();
    await studio.show(log().getByText("Esto es lo que ha consultado el asistente"));
  });
  await ask(studio, "¿Cuánto le he facturado a Emelina Belda?");
  await studio.say("2.5", () => expect(log()).toContainText("¿De cuál me hablas?"));
  await studio.stop();
});

chapter("3", async () => {
  const studio = await Studio.start(page, "3");
  await studio.say("3.1");
  await page.getByRole("button", { name: "Dictar" }).click();
  await expect(page.getByRole("button", { name: "Parar y transcribir" })).toBeVisible();
  await studio.sound("3.dictado");
  await page.getByRole("button", { name: "Parar y transcribir" }).click();
  const input = page.getByLabel("Tu mensaje");
  await studio.say("3.2", () => expect(input).toHaveValue(/presupuesto/i));
  // Whisper no acierta siempre a la primera: lo que falle se corrige a la vista, como haría el usuario.
  const heard = await input.inputValue();
  console.log("Transcrito:", heard);
  await studio.say("3.3", async () => {
    await input.fill(heard.replace(/bases de \w+/, "bases de enchufe"));
    await studio.pause(1200);
    await page.getByRole("button", { name: "Enviar" }).click();
  });
  const card = page.getByTestId("proposal-card");
  await expect(card.getByTestId("proposal-total")).toHaveText("607,00 €");
  await studio.show(card.getByText("Del catálogo").first());
  await studio.say("3.4");
  const confirm = card.getByRole("button", { name: "Confirmar" });
  await studio.show(confirm);
  await studio.say("3.5");
  await confirm.click();
  await expect(card.getByRole("link", { name: "Abrir el presupuesto" })).toBeVisible();
  await studio.stop();
});

chapter("4", async () => {
  const studio = await Studio.start(page, "4");
  await page.getByRole("link", { name: "Abrir el presupuesto" }).click();
  await expect(page.getByRole("heading", { name: "P-2026-0007" })).toBeVisible();
  await expect(total()).toContainText("IVA pendiente");
  await studio.say("4.1");
  const business = page.getByRole("radio", { name: /^Empresa o profesional/ });
  await studio.show(business);
  await studio.say("4.2", async () => {
    await business.check();
    await expect(total()).toContainText("734,47 €");
  });
  await page.getByTestId("save-draft").click();
  await expect(page.getByTestId("save-draft")).toHaveText("Guardado");
  await studio.say("4.3", async () => {
    await page.getByRole("link", { name: "Vista previa" }).click();
    await expect(page.getByRole("img", { name: /Vista previa del PDF/ })).toBeVisible();
  });
  await page.getByRole("button", { name: "Descargar PDF" }).click();
  const send = page.getByRole("dialog", { name: "Pasar a «Enviado»" });
  await studio.pause(1500);
  await downloadPdf(page, send.getByRole("button", { name: "Descargar PDF" }));
  await expect(page.getByText("Presupuesto marcado como enviado.")).toBeVisible();
  await studio.say("4.4", async () => {
    await section("Presupuestos");
    await page.getByRole("link", { name: /P-2026-0007/ }).click();
    await page.getByRole("button", { name: "Marcar aceptado" }).click();
    await studio.pause(900);
    await page.getByRole("dialog").getByRole("button", { name: "Marcar aceptado" }).click();
    await expect(page.getByText("marcado como aceptado")).toBeVisible();
  });
  await page.getByRole("link", { name: "Facturar", exact: true }).click();
  await studio.say("4.5", async () => {
    await page.getByRole("radio", { name: /^Anticipo/ }).check();
    await studio.type(page.getByLabel("¿Cuánto te ha pagado el cliente?"), "300");
  });
  await page.getByRole("button", { name: "Preparar el borrador" }).click();
  await studio.say("4.6", () => issue(studio, "FK-2026-0005"));
  await section("Presupuestos");
  await page.getByRole("link", { name: /P-2026-0007/ }).click();
  await page.getByRole("link", { name: /^(Facturar|Ver lo facturado)$/ }).click();
  await studio.say("4.7", async () => {
    await page.getByRole("radio", { name: /^Final/ }).check();
    await page.getByRole("button", { name: "Preparar el borrador" }).click();
    await expect(total()).toContainText("434,47 €");
  });
  await issue(studio, "FK-2026-0006");
  await studio.say("4.8", async () => {
    await page.getByRole("link", { name: "Ver PDF" }).click();
    await studio.show(page.getByRole("img", { name: /Vista previa del PDF/ }));
  });
  await studio.stop();
});

chapter("5", async () => {
  const studio = await Studio.start(page, "5");
  await section("Facturas");
  await studio.say("5.1", async () => {
    await studio.pause(1500);
    await studio.show(page.getByRole("link", { name: /FK-2026-0003/ }));
  });
  await section("Chat");
  await ask(studio, "Néstor me ha pagado la factura del portero automático por transferencia");
  const card = page.getByTestId("proposal-card").last();
  const confirm = card.getByRole("button", { name: "Confirmar" });
  await studio.show(confirm);
  await studio.say("5.2");
  await confirm.click();
  await expect(confirm).toBeHidden();
  await studio.pause(1200);

  await section("Facturas");
  await page.getByRole("link", { name: /FK-2026-0001/ }).click();
  await studio.say("5.3", async () => {
    await page.getByRole("button", { name: "Apuntar cobro" }).click();
    const payment = page.getByRole("dialog", { name: "Apuntar cobro" });
    await studio.type(payment.getByLabel("Importe (€)"), "200");
    await payment.getByRole("radio", { name: "Transferencia" }).check();
    await payment.getByRole("button", { name: "Apuntar cobro" }).click();
    await expect(page.getByText("Quedan 137,70 €").first()).toBeVisible();
  });
  await studio.say("5.4", async () => {
    await page.getByRole("button", { name: "Reclamar" }).click();
    await expect(page.getByRole("dialog").getByLabel("Mensaje")).toHaveValue(/137,70 €/);
  });
  await page.getByRole("dialog").getByRole("button", { name: "Cerrar" }).click();

  await section("Facturas");
  await page.getByRole("link", { name: /FK-2026-0003/ }).click();
  await studio.say("5.5", async () => {
    await page.getByRole("button", { name: "Más acciones de la factura" }).click();
    await page.getByRole("menuitem", { name: "Corregir la factura" }).click();
    await page.getByRole("radio", { name: "Me equivoqué en una cantidad o en un precio" }).check();
  });
  const hours = page.getByRole("listitem").filter({ hasText: "Mano de obra de oficial" });
  await studio.show(hours);
  await studio.say("5.6", async () => {
    await studio.type(hours.getByLabel("Cantidad (h)"), "4");
    await page.getByRole("button", { name: "Preparar la rectificativa" }).click();
    await expect(page.getByLabel("Motivo")).toBeVisible();
  });
  await issue(studio, "R-2026-0001");
  await section("Facturas");
  await studio.say("5.7", async () => {
    await page.getByRole("button", { name: "Exportar" }).click();
    const book = page.getByRole("dialog", { name: "Exportar el libro de facturas" });
    await expect(book).toContainText("Entran 3 facturas");
    await studio.pause(1500);
    const download = page.waitForEvent("download");
    await book.getByRole("button", { name: "Descargar" }).click();
    expect((await download).suggestedFilename()).toMatch(/\.xlsx$/);
    await expect(book).toContainText("Descargado");
  });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await studio.stop();
});

/**
 * Provisional: a veces la lista abre en «Aprobados» con documentos por revisar (DocumentListView.vue
 * decide antes de que llegue la primera carga). Se elige el filtro hasta que se queda.
 */
async function toReview(where = page) {
  await expect(async () => {
    await where.getByRole("button", { name: "Para revisar" }).click();
    await expect(where.getByRole("link", { name: /doc-053\.pdf/ })).toBeVisible({ timeout: 1000 });
  }).toPass();
}

chapter("6", async () => {
  await section("Documentos");
  await toReview();
  const studio = await Studio.start(page, "6");
  await studio.say("6.1");
  await page.getByRole("link", { name: /doc-052\.pdf/ }).click();
  await expect(page.getByText("La base imponible no coincide")).toBeVisible();
  await studio.say("6.2", async () => {
    await studio.pause(3500);
    await page.getByRole("button", { name: "Ir al dato" }).click();
  });
  const keep = page.getByRole("checkbox", { name: "Lo dejo así" });
  await studio.show(keep);
  await studio.say("6.3", async () => {
    await keep.check();
    await studio.pause(1200);
    await page.getByRole("button", { name: "Aprobar" }).click();
    await expect(page.getByText("Aprobado. Ya cuenta para tus consultas.")).toBeVisible();
  });

  await section("Documentos");
  await toReview();
  await studio.say("6.4", async () => {
    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: "Subir PDF" }).click();
    await (await chooser).setFiles(`${REPO}/samples/electricista/doc-004.pdf`);
    await expect(page.getByRole("link", { name: /doc-004\.pdf/ })).toContainText("Para revisar");
  });
  await page.getByRole("link", { name: /doc-004\.pdf/ }).click();
  await expect(page.getByText("frases que parecen dirigidas a un sistema")).toBeVisible();
  await expect(page.getByLabel("Número", { exact: true })).toHaveValue("F-2025-0003");
  await studio.say("6.5");
  await studio.say("6.6", async () => {
    const zoom = page.getByRole("button", { name: "Acercar" });
    await zoom.click();
    await zoom.click();
    await studio.show(page.getByRole("img", { name: /del documento original/ }), "end");
  });
  await studio.pause(1500);
  await studio.stop();
});

chapter("7", async () => {
  const studio = await Studio.start(page, "7");
  await section("Compras");
  await studio.say("7.1", async () => {
    await page.getByLabel("Periodo").selectOption({ label: "Todas las fechas" });
    await expect(page.getByText("Total 834,66 €")).toBeVisible();
  });
  await studio.show(page.getByRole("link", { name: /Material Eléctrico Ferrández/ }));
  await section("Chat");
  await ask(studio, "¿A cuánto me sale el foco empotrable?");
  await expect(log()).toContainText("te sale a 11,2303 €");
  await studio.show(log().getByText("El foco empotrable te sale a"), "start");
  await studio.say("7.2");
  await section("Catálogo");
  await studio.say("7.3");
  await studio.say("7.4", async () => {
    await page.getByRole("button", { name: /^Sugerencias de tu histórico/ }).click();
    const suggestion = page.getByText("Mediana de 3 facturas").first();
    await studio.show(suggestion);
  });
  await studio.stop();
});

chapter("8", async () => {
  const studio = await Studio.start(page, "8");
  await pickFromMenu(page, "Mis datos");
  await studio.say("8.1", async () => {
    await studio.pause(2000);
    await studio.show(page.getByLabel("IBAN (opcional)"));
  });
  await pickFromMenu(page, "Ajustes");
  await studio.say("8.2");
  await studio.say("8.3", async () => {
    await page.getByRole("radio", { name: "Oscuro" }).check();
    await studio.pause(1800);
    await page.getByRole("radio", { name: "Claro" }).check();
  });
  await page.getByRole("link", { name: /^Seguridad/ }).click();
  await studio.say("8.4", async () => {
    await page.getByRole("button", { name: "Activar" }).click();
    await studio.show(page.getByRole("img", { name: "Código QR para tu app de códigos" }));
  });
  await studio.show(page.getByRole("heading", { name: "Sesiones abiertas" }));
  await studio.say("8.5");
  await studio.stop();
});

chapter("9", async (browser) => {
  // El móvil entra con la misma sesión.
  const phone = await newContext(browser, {
    hasTouch: true,
    isMobile: true,
    storageState: await context.storageState(),
    viewport: { width: 390, height: 844 },
  });
  const mobile = await newPage(phone, errors);
  await mobile.goto("/facturas");
  await expect(mobile.getByText("FK-2026-0006")).toBeVisible();
  const studio = await Studio.start(mobile, "9");
  await studio.say("9.1", () => studio.show(mobile.getByRole("link", { name: /FK-2026-0001/ })));
  await mobile.getByRole("link", { name: /FK-2026-0001/ }).click();
  await expect(mobile.getByText("Quedan 137,70 €").first()).toBeVisible();
  await studio.pause(1500);

  await mobile.goto("/documentos");
  await toReview(mobile);
  await mobile.evaluate(() => window.scrollTo(0, 0));
  await studio.say("9.2", async () => {
    const chooser = mobile.waitForEvent("filechooser");
    await mobile.getByRole("button", { name: "Hacer foto" }).click();
    await (await chooser).setFiles("/video/photo.jpg");
    await expect(mobile.getByRole("img", { name: "Hoja 1 de 1" })).toBeVisible();
  });
  await mobile.getByRole("button", { name: "Subir documento" }).click();
  await studio.pause(1500);
  await mobile.getByRole("button", { name: "Entendido", exact: true }).click();
  const read = mobile.getByRole("link", { name: /^Abrir Foto/ });
  await studio.say("9.3", () => expect(read).toContainText("Listo para aprobar"));
  await studio.show(read);
  await read.click();
  const number = mobile.getByLabel("Número", { exact: true });
  await expect(number).toHaveValue("FV25-7718");
  await studio.say("9.4", async () => {
    await studio.show(number);
    await mobile.getByRole("button", { name: /^(Aprobar|Confirmar)$/ }).click();
    await expect(mobile.getByText(/^(Aprobado|Confirmad)/).first()).toBeVisible();
  });

  await mobile.goto("/facturas");
  await expect(mobile.getByText("FK-2026-0006")).toBeVisible();
  await studio.say("9.5", async () => {
    await phone.setOffline(true);
    await expect(mobile.getByText(/Sin conexión/).first()).toBeVisible();
  });
  await studio.stop();
  await phone.close();
});

chapter("10", async () => {
  const closing = await context.newPage();
  await closing.goto(new URL("closing.html", import.meta.url).href);
  const studio = await Studio.start(closing, "10");
  await studio.say("10.1");
  await studio.say("10.2", () => closing.getByText("Qué falta").click());
  await studio.say("10.3");
  await studio.stop();
  await closing.close();
});
