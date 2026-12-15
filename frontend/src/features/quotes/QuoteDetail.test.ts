import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ quoteAction: vi.fn(), duplicateQuote: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  searchCustomers: vi.fn().mockResolvedValue({ ok: true, data: [] }),
}));

import type { Quote } from "./api";
import QuoteDetail from "./QuoteDetail.vue";
import { quote, sentQuote, testRouter, version } from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountDetail(q: Quote = sentQuote(), v = q.current_version) {
  const router = testRouter();
  await router.push("/presupuestos/x");
  await router.isReady();
  wrapper = mount(QuoteDetail, {
    props: { quote: q, version: v },
    global: { plugins: [router] },
    attachTo: document.body,
  });
  await flushPromises();
  return { w: wrapper, router };
}
const button = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().includes(text));
const actions = (w: VueWrapper) => w.get("[data-testid=actions]");

beforeEach(() => {
  setActivePinia(createPinia());
  api.quoteAction.mockReset();
  api.duplicateQuote.mockReset();
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("QuoteDetail", () => {
  it("un enviado ofrece aceptar, rechazar y modificar, y el total viene de la API req('RF-PR-04')", async () => {
    const { w } = await mountDetail();
    expect(w.get("h1").text()).toContain("P-2026-0015");
    expect(button(w, "Marcar aceptado")).toBeTruthy();
    expect(button(w, "Marcar rechazado")).toBeTruthy();
    expect(button(w, "Modificar")).toBeTruthy();
    expect(money(w.text())).toContain("148,50 €");
  });

  it("aceptar pide confirmación y envía la versión de bloqueo req('RF-PR-04')", async () => {
    api.quoteAction.mockResolvedValue({ ok: true, data: sentQuote({ status: "accepted" }) });
    const { w } = await mountDetail(sentQuote({ lock_version: 7 }));
    await button(w, "Marcar aceptado")!.trigger("click");
    const dialog = w.get("[role=dialog]");
    expect(api.quoteAction).not.toHaveBeenCalled();
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Marcar aceptado")!
      .trigger("click");
    await flushPromises();
    expect(api.quoteAction).toHaveBeenCalledWith(expect.any(String), "accept", 7);
    expect(w.emitted("updated")).toHaveLength(1);
  });

  it("rechazar pide confirmación y se puede cancelar req('RF-PR-04')", async () => {
    const { w } = await mountDetail();
    await button(w, "Marcar rechazado")!.trigger("click");
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Volver")!
      .trigger("click");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.quoteAction).not.toHaveBeenCalled();
  });

  it("con una versión nueva sin enviar, aceptar y rechazar quedan bloqueados req('RF-PR-05')", async () => {
    const { w } = await mountDetail(sentQuote({ has_unsent_version: true }));
    expect(button(w, "Marcar aceptado")!.attributes("aria-disabled")).toBeDefined();
    expect(button(w, "Marcar rechazado")!.attributes("aria-disabled")).toBeDefined();
    expect(w.text()).toContain("Tienes una versión nueva sin enviar");
    expect(w.text()).toContain("Seguir con la versión");
    expect(button(w, "Modificar")).toBeUndefined();
  });

  it("modificar crea la versión nueva y avisa al padre req('RF-PR-05')", async () => {
    api.quoteAction.mockResolvedValue({ ok: true, data: quote() });
    const { w } = await mountDetail();
    await button(w, "Modificar")!.trigger("click");
    await flushPromises();
    expect(api.quoteAction).toHaveBeenCalledWith(expect.any(String), "revise", 1);
    expect(w.emitted("updated")).toHaveLength(1);
  });

  it("un 409 explica el motivo y pide recargar req('RF-PR-04')", async () => {
    api.quoteAction.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.quoteModified,
    });
    const { w } = await mountDetail();
    await button(w, "Marcar aceptado")!.trigger("click");
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Marcar aceptado")!
      .trigger("click");
    await flushPromises();
    expect(w.emitted("refresh")).toHaveLength(1);
    expect(w.find("[role=alert]").exists()).toBe(true);
  });

  it("un rechazado ofrece duplicar como acción principal req('RF-PR-06')", async () => {
    const { w } = await mountDetail(sentQuote({ status: "rejected" }));
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Duplicar")).toBeTruthy();
  });

  it("una versión sustituida se ve en solo lectura con enlace a la vigente req('RF-PR-05')", async () => {
    const q = sentQuote({ in_force_version: 2 });
    const old = version({ state: "superseded", version: 1, missing_send_data: [] });
    const { w } = await mountDetail(q, old);
    expect(w.text()).toContain("ha sido sustituida");
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Modificar")).toBeUndefined();
  });

  it("en solo lectura no hay acciones que escriban req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    const { w } = await mountDetail();
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Modificar")).toBeUndefined();
    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(actions(w).findAll("a").length).toBeGreaterThan(0);
  });

  it("el estado se dice con texto, no solo con color req('RNF-10')", async () => {
    const { w } = await mountDetail();
    expect(w.get("h1").text()).toContain("P-2026-0015");
    expect(w.text()).toContain("Enviado");
  });
});
