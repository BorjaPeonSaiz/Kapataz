import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import type { DocumentSummary } from "./api";
import DocumentRow from "./DocumentRow.vue";
import { card, summary } from "./testing";

async function row(over: Partial<DocumentSummary>, props: Record<string, unknown> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  return mount(DocumentRow, {
    props: { document: summary("D1", over), ...props },
    global: { plugins: [router] },
  });
}
const READY = {
  status: "ready",
  kind: "factura_proveedor",
  quick_confirm: true,
  card,
} as const;

describe("DocumentRow", () => {
  it("la tarjeta de confirmación dice la clase en palabras y el resumen req('RF-IN-06') req('RN-14')", async () => {
    const w = await row(READY);
    expect(w.get('[data-testid="quick-summary"]').text().replace(/\s+/g, " ")).toBe(
      "Factura de proveedorSuministros Pérez · 2026/118 · 12/11/2026184,30 €",
    );
    expect(w.findAll("button").map((b) => b.text())).toEqual(["Confirmar"]);
    expect(w.get("a").text()).toBe("Revisar");
    expect(w.get("a").attributes("href")).toBe("/documentos/D1");
  });

  it("lo que no admite la confirmación rápida solo se abre req('RF-IN-06')", async () => {
    const photo = await row({ ...READY, origin: "photo", quick_confirm: false });
    expect(photo.findAll("button")).toHaveLength(0);
    expect(photo.attributes("href")).toBe("/documentos/D1");
    expect(photo.find('[data-testid="photo-icon"]').exists()).toBe(true);
    expect(photo.text()).toContain("Foto");
  });

  it("sin suscripción no se confirma req('RN-12')", async () => {
    const w = await row(READY, { readOnly: true });
    expect(w.findAll("button")).toHaveLength(0);
    expect(w.attributes("href")).toBe("/documentos/D1");
  });

  it("si cambió mientras se miraba, solo queda «Revisar» req('RF-IN-06')", async () => {
    const w = await row(READY, { mustReview: true });
    expect(w.findAll("button")).toHaveLength(0);
    expect(w.get("a").text()).toBe("Revisar");
    expect(w.get('[role="status"]').text()).toContain("Este documento ha cambiado");
  });

  it("confirmado ofrece «Deshacer» y, ya excluido, «Volver a revisar» req('RF-IN-06')", async () => {
    const w = await row({ ...READY, status: "approved" }, { confirmed: true });
    expect(w.text()).toContain("Confirmado");
    await w.get("button").trigger("click");
    expect(w.get("button").text()).toBe("Deshacer");
    await w.setProps({ document: summary("D1", { ...READY, status: "excluded" }) });
    expect(w.get("button").text()).toBe("Volver a revisar");
    await w.get("button").trigger("click");
    expect(w.emitted("act")).toEqual([["undo"], ["reopen"]]);
  });

  it("una compra aprobada lleva «Compra», y una venta, no req('RN-14') req('RNF-10')", async () => {
    const bought = await row({ status: "approved", kind: "albaran_proveedor" });
    const sold = await row({ status: "approved", kind: "factura" });
    const waiting = await row({ status: "needs_review", kind: "factura_proveedor" });
    expect(bought.text()).toContain("Compra");
    expect(sold.text()).not.toContain("Compra");
    expect(waiting.text()).not.toContain("Compra");
  });

  it("una foto que no se lee pide repetirla, sin tono de error req('RF-IN-10')", async () => {
    const w = await row({ status: "failed", failure: "photo_unreadable", origin: "photo" });
    expect(w.text()).toContain("Repite la foto");
    expect(w.html()).not.toContain("text-danger");
    const other = await row({ status: "failed", failure: "encrypted" });
    expect(other.text()).toContain("No se ha podido leer");
  });
});
