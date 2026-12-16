import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

const api = vi.hoisted(() => ({ createQuote: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const customers = vi.hoisted(() => ({ searchCustomers: vi.fn(), createCustomer: vi.fn() }));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customers,
}));

import QuoteCreateView from "./QuoteCreateView.vue";
import { CUSTOMER_ID, quote, QUOTE_ID, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;

async function mountCreate() {
  const router = testRouter();
  await router.push("/presupuestos/nuevo");
  await router.isReady();
  wrapper = mount(QuoteCreateView, {
    global: { plugins: [router] },
    attachTo: document.body,
  });
  await flushPromises();
  return { w: wrapper, router };
}
const submit = async (w: VueWrapper) => {
  await w.get("form").trigger("submit");
  await flushPromises();
};
const type = async (w: VueWrapper, text: string) => {
  await w.get("input[role=combobox]").setValue(text);
  await vi.advanceTimersByTimeAsync(300);
  await flushPromises();
};

beforeEach(() => {
  vi.useFakeTimers();
  setActivePinia(createPinia());
  api.createQuote.mockReset();
  customers.searchCustomers.mockReset();
  customers.createCustomer.mockReset();
  customers.searchCustomers.mockResolvedValue({
    ok: true,
    data: { items: [{ id: CUSTOMER_ID, name: "Ana Gil" }] },
  });
  api.createQuote.mockResolvedValue({ ok: true, data: quote() });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("QuoteCreateView", () => {
  it("sin cliente no crea nada y pone el foco en el campo req('RF-PR-01')", async () => {
    const { w } = await mountCreate();
    await submit(w);
    expect(api.createQuote).not.toHaveBeenCalled();
    expect(w.text()).toContain("Elige un cliente o crea uno nuevo.");
    expect(document.activeElement).toBe(w.get("input[role=combobox]").element);
  });

  it("con un cliente existente crea el borrador y abre el editor req('RF-PR-01')", async () => {
    const { w, router } = await mountCreate();
    await type(w, "ana");
    await w.get("input[role=combobox]").trigger("keydown", { key: "ArrowDown" });
    await w.get("input[role=combobox]").trigger("keydown", { key: "Enter" });
    await w.get("input:not([role=combobox])").setValue("Reforma de cocina");
    await submit(w);
    expect(api.createQuote).toHaveBeenCalledWith({
      customer_id: CUSTOMER_ID,
      subject: "Reforma de cocina",
      validity_days: 30,
    });
    expect(customers.createCustomer).not.toHaveBeenCalled();
    expect(router.currentRoute.value.params.id).toBe(QUOTE_ID);
  });

  it("un cliente nuevo se crea al pulsar «Crear borrador», no antes req('RF-PR-01')", async () => {
    // El servidor filtra por nombre: ningún cliente se llama así.
    customers.searchCustomers.mockResolvedValue({ ok: true, data: { items: [] } });
    customers.createCustomer.mockResolvedValue({
      ok: true,
      data: { id: "n1", name: "Pepe Nuevo" },
    });
    const { w } = await mountCreate();
    await type(w, "Pepe Nuevo");
    const input = w.get("input[role=combobox]");
    await input.trigger("keydown", { key: "ArrowDown" });
    await input.trigger("keydown", { key: "Enter" });
    expect(customers.createCustomer).not.toHaveBeenCalled();
    await submit(w);
    expect(customers.createCustomer).toHaveBeenCalledWith({ name: "Pepe Nuevo" });
    expect(api.createQuote).toHaveBeenCalledWith(expect.objectContaining({ customer_id: "n1" }));
  });

  it("si falla el alta del presupuesto, el error se ve y no se pierde el cliente req('RNF-10')", async () => {
    api.createQuote.mockResolvedValue({ ok: false, status: 500 });
    const { w } = await mountCreate();
    await type(w, "ana");
    const input = w.get("input[role=combobox]");
    await input.trigger("keydown", { key: "ArrowDown" });
    await input.trigger("keydown", { key: "Enter" });
    await submit(w);
    expect(w.find("[role=alert]").exists()).toBe(true);
    expect(w.text()).toContain("No se ha podido crear el borrador");
    expect((input.element as HTMLInputElement).value).toBe("Ana Gil");
  });

  it("sin conexión lo dice y no navega req('RNF-10')", async () => {
    api.createQuote.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w, router } = await mountCreate();
    await type(w, "ana");
    const input = w.get("input[role=combobox]");
    await input.trigger("keydown", { key: "ArrowDown" });
    await input.trigger("keydown", { key: "Enter" });
    await submit(w);
    expect(router.currentRoute.value.name).toBe("quote-new");
    expect(w.find("[role=alert]").exists()).toBe(true);
  });
});
