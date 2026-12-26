import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import ChatSources from "./ChatSources.vue";
import { DOC_ID, entity } from "./testing";

async function mountSources(props: InstanceType<typeof Object> & Record<string, unknown>) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:p(.*)*", component: { template: "<div />" } }],
  });
  await router.push("/");
  return mount(ChatSources, { props: props as never, global: { plugins: [router] } });
}

const history = entity({
  kind: "document",
  id: DOC_ID,
  imported: true,
  number: "2025-014",
  issue_date: "2025-03-14",
  customer_name: "Reformas López",
});
const draftQuote = entity({
  kind: "quote",
  id: "q1111111-1111-4111-8111-111111111111",
  document_type: "quote",
  number: "P-2026-0003",
  quote_status: "draft",
});
const customer = entity({
  kind: "customer",
  id: "c2222222-2222-4222-8222-222222222222",
  document_type: null,
  number: null,
  issue_date: null,
  customer_name: "Reformas López",
});

const purchase = entity({
  kind: "purchase",
  id: DOC_ID,
  document_type: "delivery_note",
  number: "ALB-77",
  issue_date: "2026-05-20",
  customer_name: null,
  supplier_name: "Suministros Pérez",
});

describe("fuentes de la respuesta", () => {
  it("CA-CH-24b: la compra enlaza a su documento con el proveedor y la insignia «Compra», nunca «Del histórico» req('RF-CM-03')", async () => {
    const w = await mountSources({ sources: [purchase] });
    const link = w.get("a");
    expect(link.attributes("href")).toBe(`/documentos/${DOC_ID}`);
    expect(link.attributes("aria-label")).toBe(
      "Albarán ALB-77, Suministros Pérez, 20/05/2026, Compra",
    );
    expect(link.text()).toContain("Compra");
    expect(link.text()).toContain("Suministros Pérez · 20/05/2026");
    expect(w.text()).not.toContain("Del histórico");
  });

  it("CA-CH-24c: cada clase de compra tiene su nombre, también sin número req('RF-CM-04')", async () => {
    const titles = async (over: Partial<typeof purchase>) =>
      (await mountSources({ sources: [{ ...purchase, ...over }] })).get("a span.underline").text();
    expect(await titles({ document_type: "invoice" })).toBe("Factura ALB-77");
    expect(await titles({ document_type: "offer" })).toBe("Presupuesto o tarifa ALB-77");
    expect(await titles({ document_type: "offer", number: null })).toBe(
      "Presupuesto o tarifa sin número",
    );
    expect(await titles({ number: null })).toBe("Albarán sin número");
  });

  it("CA-CH-25b: el proveedor es texto plano, como el cliente req('RF-CM-03')", async () => {
    const supplier = { ...customer, kind: "supplier" as const, customer_name: null };
    const w = await mountSources({
      sources: [
        { ...supplier, supplier_name: "Suministros Pérez" },
        { ...supplier, id: "v2" },
      ],
    });
    expect(w.find("a").exists()).toBe(false);
    expect(w.findAll("[data-testid='source']").map((row) => row.text())).toEqual([
      "Proveedor: Suministros Pérez",
      "Proveedor",
    ]);
  });

  it("CA-CH-24: el documento del histórico es un enlace con su insignia y nombre accesible completo req('RF-CO-03')", async () => {
    const w = await mountSources({ sources: [history] });
    const link = w.get("a");
    expect(link.attributes("href")).toBe(`/documentos/${DOC_ID}`);
    expect(link.attributes("aria-label")).toBe(
      "Factura 2025-014, Reformas López, 14/03/2025, Del histórico",
    );
    expect(link.text()).toContain("Del histórico");
    expect(link.text()).toContain("Reformas López · 14/03/2025");
    expect(link.classes()).toContain("focus-ring");
  });

  it("CA-FA-54: la factura emitida y el presupuesto enlazan a su pantalla, sin la insignia del histórico req('RF-CO-03')", async () => {
    const invoice = entity();
    const w = await mountSources({ sources: [invoice, { ...draftQuote, quote_status: "sent" }] });
    const links = w.findAll("a");
    expect(links.map((a) => a.attributes("href"))).toEqual([
      `/facturas/${invoice.id}`,
      `/presupuestos/${draftQuote.id}`,
    ]);
    expect(links[0]!.attributes("aria-label")).toBe("Factura F-2026-0011, Marta López, 04/03/2026");
    expect(links[1]!.attributes("aria-label")).toBe(
      "Presupuesto P-2026-0003, Marta López, 04/03/2026",
    );
    expect(w.text()).not.toContain("Del histórico");
    // Con el chevron del enlace, como el documento del histórico.
    expect(w.findAll("svg.text-primary")).toHaveLength(2);
  });

  it("CA-FA-54: el cliente sigue siendo texto plano, sin enlace ni chevron req('RF-CO-03')", async () => {
    const w = await mountSources({ sources: [customer] });
    expect(w.find("a").exists()).toBe(false);
    expect(w.find("[role='link']").exists()).toBe(false);
    expect(w.find("[tabindex]").exists()).toBe(false);
    expect(w.find(".cursor-pointer").exists()).toBe(false);
    expect(w.find(".underline").exists()).toBe(false);
    expect(w.findAll("svg.text-primary")).toHaveLength(0);
    expect(w.findAll("svg.text-muted")).toHaveLength(1);
    expect(w.get("[data-testid='source']").text()).toBe("Cliente: Reformas López");
  });

  it("CA-CH-25: el presupuesto en borrador lleva la insignia «Borrador», también en su nombre accesible; los demás no req('RF-CO-03')", async () => {
    const w = await mountSources({
      sources: [draftQuote, { ...draftQuote, id: "q2", quote_status: "sent" }],
    });
    const rows = w.findAll("[data-testid='source']");
    expect(rows[0]!.text()).toContain("Borrador");
    expect(rows[0]!.get("a").attributes("aria-label")).toBe(
      "Presupuesto P-2026-0003, Marta López, 04/03/2026, Borrador",
    );
    expect(rows[1]!.text()).not.toContain("Borrador");
  });

  it("CA-CH-23: lleva el encabezado «Fuentes» y una lista req('RF-CO-03')", async () => {
    const w = await mountSources({ sources: [entity()] });
    expect(w.get("section").attributes("aria-label")).toBe("Fuentes");
    expect(w.get("h3").text()).toBe("Fuentes");
    expect(w.findAll("ul > li")).toHaveLength(1);
  });

  it("CA-CH-26: con más de cinco se ven cinco y «Ver las n fuentes» enseña el resto req('RF-CO-03')", async () => {
    const many = Array.from({ length: 8 }, (_, i) => entity({ id: `e${i}`, number: `F-${i}` }));
    const w = await mountSources({ sources: many, truncated: true });
    expect(w.findAll("[data-testid='source']")).toHaveLength(5);
    const button = w.get("button");
    expect(button.text()).toBe("Ver las 8 fuentes");
    expect(button.attributes("aria-expanded")).toBe("false");
    await button.trigger("click");
    expect(w.findAll("[data-testid='source']")).toHaveLength(8);
    expect(w.get("button").attributes("aria-expanded")).toBe("true");
    expect(w.text()).toContain("Hay más documentos de los que se muestran aquí.");
  });

  it("con cinco o menos no hay botón ni aviso de que faltan req('RF-CO-03')", async () => {
    const w = await mountSources({ sources: [entity()] });
    expect(w.find("button").exists()).toBe(false);
    expect(w.text()).not.toContain("Hay más documentos");
  });

  it("un documento sin número no deja huecos ni muestra el UUID req('RF-CO-03')", async () => {
    const w = await mountSources({
      sources: [{ ...history, number: null, document_type: "quote", issue_date: null }],
    });
    expect(w.text()).toContain("Presupuesto sin número");
    expect(w.text()).not.toContain(DOC_ID);
    expect(w.text()).not.toMatch(/\b[cdfpvm]\d\b/);
  });

  it("CA-CH-38: los textos largos sin espacios se parten en vez de desbordar req('RNF-10')", async () => {
    const w = await mountSources({ sources: [{ ...customer, customer_name: "X".repeat(120) }] });
    expect(w.find("[data-testid='source'] .break-words").exists()).toBe(true);
    expect(w.find(".truncate").exists()).toBe(false);
  });

  it("CA-CH-35: las filas con enlace y el botón miden al menos 44 px req('RNF-10')", async () => {
    const many = [history, ...Array.from({ length: 6 }, (_, i) => entity({ id: `e${i}` }))];
    const w = await mountSources({ sources: many });
    expect(w.get("a").classes()).toContain("min-h-11");
    expect(w.get("button").classes()).toContain("min-h-11");
  });
});
