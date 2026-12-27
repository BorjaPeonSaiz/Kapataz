import { describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";

const api = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentFile: vi.fn(),
  getCustomerCandidates: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("@/stores/documents", () => ({
  useDocumentsStore: () => ({ items: [], connect: vi.fn(), disconnect: vi.fn() }),
}));

import DocumentReviewView from "./DocumentReviewView.vue";

async function mountView() {
  api.getDocument.mockResolvedValue({
    ok: true,
    data: {
      id: "d1",
      filename: "factura.pdf",
      status: "excluded",
      kind: null,
      uploaded_at: "2026-01-01T10:00:00Z",
      review_reasons: [],
      suspicious_content: [],
      extraction: null,
    },
  });
  api.getDocumentFile.mockResolvedValue({ ok: false });
  api.getCustomerCandidates.mockResolvedValue({ ok: false });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/documentos", name: "documents", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: DocumentReviewView },
    ],
  });
  await router.push("/documentos/d1");
  const w = mount(DocumentReviewView, { global: { plugins: [createPinia(), router] } });
  await flushPromises();
  return w;
}

describe("DocumentReviewView", () => {
  it("rinde los encabezados de los dos paneles bajo el h1 req('RF-IN-06')", async () => {
    const w = await mountView();

    const h2 = w.findAll("h2").map((h) => h.text());
    expect(h2).toContain("Documento original");
    expect(h2).toContain("Datos extraídos");
    expect(w.get("h1").text()).toBe("factura.pdf");
    // En móvil hacen ese papel las pestañas: los encabezados solo se muestran desde 640 px.
    for (const h of w.findAll("h2")) expect(h.classes()).toContain("sm:block");
  });

  it("es el destino del enlace «Saltar al contenido» req('RNF-10')", async () => {
    const w = await mountView();

    expect(w.get("main").attributes("id")).toBe("contenido");
  });
});
