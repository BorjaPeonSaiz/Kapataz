import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({ getProfessional: vi.fn(), saveProfessional: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const customersApi = vi.hoisted(() => ({ getCustomer: vi.fn(), updateCustomer: vi.fn() }));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customersApi,
}));

import CustomerSheet from "@/features/customers/CustomerSheet.vue";
import { CUSTOMER_ID, professional, testRouter } from "@/features/invoices/testing";
import ProfileView from "./ProfileView.vue";

let wrapper: VueWrapper | null = null;

async function mountProfile(query = "") {
  const router = testRouter([{ path: "/mis-datos", name: "profile", component: ProfileView }]);
  await router.push(`/mis-datos${query}`);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}
const field = (w: VueWrapper, name: string) =>
  w.get<HTMLInputElement>(`[data-field=${name}] input`);
const labelOf = (w: VueWrapper, name: string) => w.get(`[data-field=${name}] label`).text();

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getProfessional.mockResolvedValue({ ok: true, data: professional() });
  api.saveProfessional.mockResolvedValue({ ok: true, data: professional({ lock_version: 2 }) });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
});

describe("Mis datos", () => {
  it("CA-FA-02: se guarda con botón; solo el nombre es obligatorio y lo de emitir lo dice su etiqueta req('RF-CF-01')", async () => {
    const { w } = await mountProfile();
    expect(labelOf(w, "name")).toContain("Obligatorio");
    expect(labelOf(w, "taxId")).toContain("Necesario para emitir");
    expect(labelOf(w, "address")).toContain("Necesario para emitir");
    expect(labelOf(w, "phone")).toContain("opcional");

    await field(w, "taxId").setValue("");
    await field(w, "address").setValue("");
    expect(api.saveProfessional).not.toHaveBeenCalled();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.saveProfessional).toHaveBeenCalledTimes(1);
    expect(api.saveProfessional.mock.calls[0]![0]).toMatchObject({
      tax_id: null,
      address: null,
      lock_version: 1,
    });
    expect(w.text()).toContain("Datos guardados.");
  });

  it("CA-FA-02: sin nombre no se guarda y el foco va al campo req('RF-CF-01')", async () => {
    const { w } = await mountProfile();
    await field(w, "name").setValue("  ");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.saveProfessional).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(field(w, "name").element);
    expect(w.text()).toContain("Escribe tu nombre o tu razón social.");
  });

  it("CA-FA-03: con facturas emitidas el NIF es de solo lectura, con su motivo asociado req('RF-CF-01') req('RF-FA-04')", async () => {
    api.getProfessional.mockResolvedValue({
      ok: true,
      data: professional({ tax_id_locked: true }),
    });
    const { w } = await mountProfile();
    const input = field(w, "taxId");
    expect(input.attributes("readonly")).toBeDefined();
    const hint = w.get(`#${input.attributes("aria-describedby")!.split(" ")[0]!}`);
    expect(hint.text()).toContain("ya has emitido facturas con este NIF");
  });

  it("CA-FA-04: si la serie choca con el histórico se ve el aviso con un ejemplo y «Usar» con la propuesta req('RF-FA-02')", async () => {
    api.getProfessional.mockResolvedValue({
      ok: true,
      data: professional({
        series_locked: true,
        series_clash: { example: "F-2026-0042", proposed_series: "FA" },
      }),
    });
    const { w } = await mountProfile();
    expect(w.text()).toContain("como la F-2026-0042");
    // Aunque haya emitidas, con el choque la serie se puede cambiar (excepción de la fase 2.2).
    expect(field(w, "series").attributes("readonly")).toBeUndefined();
    await w
      .findAll("button")
      .find((b) => b.text() === "Usar FA")!
      .trigger("click");
    await flushPromises();
    expect(field(w, "series").element.value).toBe("FA");
    expect(document.activeElement).toBe(field(w, "series").element);
  });

  it("llega desde «Completar» con el campo enfocado y vuelve a la factura al guardar req('RF-FA-01')", async () => {
    const { w, router } = await mountProfile("?campo=issuer_tax_id&volver=/facturas/abc");
    expect(document.activeElement).toBe(field(w, "taxId").element);
    await field(w, "taxId").setValue("12345678Z");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe("/facturas/abc");
  });

  it("una vuelta a otro sitio que no es de la app se ignora req('RF-CF-01')", async () => {
    const { w, router } = await mountProfile("?volver=https://otra.example/x");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("profile");
  });

  it("si se cambió en otro sitio no se pisa: se avisa y se conserva lo escrito req('RF-CF-01')", async () => {
    api.saveProfessional.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.dataModified,
    });
    const { w } = await mountProfile();
    await field(w, "address").setValue("C/ Nueva 9");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.text()).toContain("Tus datos han cambiado en otro sitio");
    expect(field(w, "address").element.value).toBe("C/ Nueva 9");
  });
});

describe("hoja del cliente", () => {
  async function mountSheet(focus?: "taxId" | "address") {
    wrapper = mount(CustomerSheet, {
      props: { customerId: CUSTOMER_ID, focus },
      attachTo: document.body,
    });
    await flushPromises();
    return wrapper;
  }

  beforeEach(() => {
    customersApi.getCustomer.mockResolvedValue({
      ok: true,
      data: {
        id: CUSTOMER_ID,
        name: "Comunidad Calle Mayor 3",
        tax_id: null,
        address: null,
        lock_version: 3,
      },
    });
  });

  it("CA-FA-05: guarda nombre, NIF y domicilio y dice qué no cambia req('RF-FA-01')", async () => {
    customersApi.updateCustomer.mockImplementation(async (_id: string, body: object) => ({
      ok: true,
      data: { id: CUSTOMER_ID, ...body },
    }));
    const w = await mountSheet("address");
    expect(document.activeElement).toBe(field(w, "address").element);
    expect(w.text()).toContain(
      "Las facturas ya emitidas y los presupuestos ya enviados se quedan como están.",
    );
    await field(w, "taxId").setValue("H12345678");
    await field(w, "address").setValue("C/ Mayor 3");
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await flushPromises();
    expect(customersApi.updateCustomer).toHaveBeenCalledWith(CUSTOMER_ID, {
      name: "Comunidad Calle Mayor 3",
      tax_id: "H12345678",
      address: "C/ Mayor 3",
      lock_version: 3,
    });
    expect(w.emitted("saved")).toHaveLength(1);
  });

  it("CA-FA-05: con un NIF repetido no guarda ni da el nombre del otro cliente req('RN-10')", async () => {
    customersApi.updateCustomer.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.customerTaxIdTaken,
      detail: "El NIF ya es de Otro Cliente SL",
    });
    const w = await mountSheet();
    await field(w, "taxId").setValue("B11111111");
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Otro cliente ya tiene ese NIF");
    expect(w.text()).not.toContain("Otro Cliente SL");
    expect(w.emitted("saved")).toBeUndefined();
  });
});
