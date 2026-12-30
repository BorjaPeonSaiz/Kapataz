import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { online } from "@/lib/online";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ listQuotes: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import QuoteListView from "./QuoteListView.vue";
import { counts, summary, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
const page = (items = [summary("a")], next: string | null = null) => ({
  ok: true,
  data: { items, next_cursor: next, counts },
});
const money = (s: string) => s.replace(/\s/g, " ");

async function mountList(path = "/presupuestos") {
  const router = testRouter();
  await router.push(path);
  await router.isReady();
  wrapper = mount(QuoteListView, {
    global: { plugins: [router] },
    attachTo: document.body,
  });
  await flushPromises();
  return { w: wrapper, router };
}

beforeEach(() => {
  setActivePinia(createPinia());
  api.listQuotes.mockReset();
  api.listQuotes.mockResolvedValue(page());
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("QuoteListView", () => {
  it("lista los presupuestos con su número, cliente y total req('RF-PR-01')", async () => {
    const { w } = await mountList();
    const card = w.get("[data-testid=quote-card]");
    expect(card.text()).toContain("P-2026-0014");
    expect(card.text()).toContain("Marta López García");
    expect(money(card.text())).toContain("4235,00 €");
    expect(w.get("h1").text()).toBe("Presupuestos");
  });

  it("enseña «sin IVA» y no un total cuando el IVA está pendiente req('RN-02')", async () => {
    api.listQuotes.mockResolvedValue(
      page([summary("a", { status: "draft", vat_status: "pending", total: null, base: "135.00" })]),
    );
    const { w } = await mountList();
    const card = w.get("[data-testid=quote-card]");
    expect(money(card.text())).toContain("135,00 € sin IVA");
    expect(card.attributes("data-draft")).toBe("true");
  });

  it("avisa de las líneas sin precio req('RF-PR-01')", async () => {
    api.listQuotes.mockResolvedValue(page([summary("a", { unpriced_lines: 2 })]));
    const { w } = await mountList();
    expect(w.get("[data-testid=quote-card]").text()).toContain("2 líneas sin precio");
  });

  it("muestra el esqueleto mientras carga req('RNF-10')", async () => {
    api.listQuotes.mockReturnValue(new Promise(() => {}));
    const { w } = await mountList();
    expect(w.find("[data-testid=skeleton]").exists()).toBe(true);
    expect(w.get("[role=status]").text()).not.toBe("");
  });

  it("sin presupuestos propone crear el primero req('RF-PR-01')", async () => {
    api.listQuotes.mockResolvedValue(page([]));
    const { w } = await mountList();
    expect(w.text()).toContain("Todavía no tienes presupuestos");
    expect(w.findAll("a").some((a) => a.attributes("href") === "/presupuestos/nuevo")).toBe(true);
  });

  it("un filtro sin resultados ofrece ver todos req('RF-PR-01')", async () => {
    api.listQuotes.mockResolvedValue(page([]));
    const { w, router } = await mountList("/presupuestos?estado=accepted");
    expect(api.listQuotes).toHaveBeenCalledWith(expect.objectContaining({ status: ["accepted"] }));
    const show = w.findAll("button").find((b) => b.text().includes("Ver todos"))!;
    await show.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.estado).toBeUndefined();
  });

  it("el filtro vive en la URL y marca el botón activo req('RF-PR-01')", async () => {
    const { w, router } = await mountList();
    const buttons = w.findAll("[aria-pressed]");
    expect(buttons.find((b) => b.attributes("aria-pressed") === "true")!.text()).toContain("Todos");
    await buttons.find((b) => b.text().startsWith("Enviados"))!.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.estado).toBe("sent");
    expect(api.listQuotes).toHaveBeenLastCalledWith(expect.objectContaining({ status: ["sent"] }));
  });

  it("la búsqueda espera 400 ms tras la última tecla req('RF-PR-01')", async () => {
    vi.useFakeTimers();
    const { w, router } = await mountList();
    await w.get("input[type=search]").setValue("mar");
    await vi.advanceTimersByTimeAsync(399);
    expect(router.currentRoute.value.query.q).toBeUndefined();
    await vi.advanceTimersByTimeAsync(2);
    await nextTick();
    expect(router.currentRoute.value.query.q).toBe("mar");
    expect(api.listQuotes).toHaveBeenLastCalledWith(expect.objectContaining({ q: "mar" }));
  });

  it("no borra el espacio que se acaba de escribir entre dos palabras req('RF-PR-01')", async () => {
    vi.useFakeTimers();
    const { w, router } = await mountList();
    const input = w.get<HTMLInputElement>("input[type=search]");

    await input.setValue("Marta ");
    await vi.advanceTimersByTimeAsync(1000);

    expect(router.currentRoute.value.query.q).toBe("Marta");
    expect(input.element.value).toBe("Marta ");
  });

  it("«Ver más» añade la página siguiente por cursor req('RF-PR-01')", async () => {
    api.listQuotes.mockResolvedValueOnce(page([summary("a")], "c2"));
    api.listQuotes.mockResolvedValueOnce(page([summary("b", { number: "P-2026-0013" })], null));
    const { w } = await mountList();
    const more = w.findAll("button").find((b) => b.text() === "Ver más")!;
    await more.trigger("click");
    await flushPromises();
    expect(api.listQuotes).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: "c2" }));
    expect(w.findAll("[data-testid=quote-card]")).toHaveLength(2);
    expect(w.findAll("button").some((b) => b.text() === "Ver más")).toBe(false);
  });

  it("sin conexión avisa y permite reintentar req('RNF-10')", async () => {
    api.listQuotes.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const { w } = await mountList();
    expect(w.text()).toContain("No hay conexión");
    const retry = w.findAll("button").find((b) => b.text().includes("Volver a intentarlo"))!;
    await retry.trigger("click");
    await flushPromises();
    expect(w.findAll("[data-testid=quote-card]")).toHaveLength(1);
  });

  it("al volver la red carga la lista sola, y con elementos a la vista no req('RF-MO-03')", async () => {
    api.listQuotes.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const { w } = await mountList();
    const reconnect = async () => {
      online.value = false;
      await nextTick();
      online.value = true;
      await flushPromises();
    };
    await reconnect();
    expect(w.findAll("[data-testid=quote-card]")).toHaveLength(1);
    const calls = api.listQuotes.mock.calls.length;
    await reconnect();
    expect(api.listQuotes).toHaveBeenCalledTimes(calls);
  });

  it("un error del servidor se explica y se puede reintentar req('RNF-10')", async () => {
    api.listQuotes.mockResolvedValueOnce({ ok: false, status: 500 });
    const { w } = await mountList();
    expect(w.findAll("button").some((b) => b.text().includes("Volver a intentarlo"))).toBe(true);
    expect(w.findAll("[data-testid=quote-card]")).toHaveLength(0);
  });

  it("en solo lectura se oculta «Nuevo presupuesto» req('RN-12')", async () => {
    setActivePinia(createPinia());
    useQuotesStore().readOnly = true;
    const { w } = await mountList();
    expect(w.findAll("a").some((a) => a.attributes("href") === "/presupuestos/nuevo")).toBe(false);
    expect(w.text()).toContain("Tu suscripción ha terminado");
  });
});
