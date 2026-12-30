import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentFile: vi.fn(),
  getCustomerCandidates: vi.fn(),
  correctExtraction: vi.fn(),
  approveDocument: vi.fn(),
  excludeDocument: vi.fn(),
  deleteDocument: vi.fn(),
  reopenDocument: vi.fn(),
  retryDocument: vi.fn(),
  reclassifyDocument: vi.fn(),
  listDocuments: vi.fn(),
  openDocumentEvents: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import DocumentReviewView from "./DocumentReviewView.vue";
import { useDocumentsStore } from "@/stores/documents";
import { detail, DOC_ID, reason, summary } from "./testing";
import type { DocumentDetail } from "./api";

let wrapper: VueWrapper | null = null;

async function open(doc: DocumentDetail) {
  api.getDocument.mockResolvedValue({ ok: true, data: doc });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/documentos", name: "documents", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: DocumentReviewView },
    ],
  });
  await router.push(`/documentos/${DOC_ID}`);
  wrapper = mount(
    { components: { RouterView }, template: "<RouterView />" },
    { global: { plugins: [router] }, attachTo: document.body },
  );
  await flushPromises();
  return { w: wrapper, router };
}

const button = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().includes(text));

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getDocumentFile.mockResolvedValue({ ok: false, status: 404 });
  api.getCustomerCandidates.mockResolvedValue({ ok: false, status: 404 });
  api.listDocuments.mockResolvedValue({ ok: true, data: { items: [], next_cursor: null } });
  // El flujo de progreso no llega nunca: la pantalla trabaja con lo que ya tiene.
  api.openDocumentEvents.mockReturnValue(new Promise(() => undefined));
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("DocumentReviewView: avisos aceptables", () => {
  it("una sola casilla por código y el recuento cuadra con lo que acepta el servidor req('RF-IN-05')", async () => {
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [
          reason({ field: "lines[0].amount" }),
          reason({ field: "lines[1].amount" }),
          reason({ code: "falta_dato", severity: "blocking", field: "number" }),
        ],
      }),
    );

    const boxes = w.findAll('[data-reason] input[type="checkbox"]');
    expect(boxes).toHaveLength(1);
    expect(w.text()).toContain("Lo dejo así (los 2 avisos de este tipo)");
    expect(w.text()).toContain("Te quedan 3 avisos por resolver");

    await boxes[0]!.setValue(true);
    // Marcar el código acepta los dos avisos; solo queda el bloqueante.
    expect(w.text()).toContain("Te queda 1 aviso por resolver");

    await boxes[0]!.setValue(false);
    expect(w.text()).toContain("Te quedan 3 avisos por resolver");
  });

  it("al aprobar envía el código una vez req('RF-IN-05')", async () => {
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [
          reason({ field: "lines[0].amount" }),
          reason({ field: "lines[1].amount" }),
        ],
      }),
    );
    api.approveDocument.mockResolvedValue({ ok: true, data: detail({ status: "approved" }) });

    await w.get('[data-reason] input[type="checkbox"]').setValue(true);
    expect(w.text()).toContain("Todo revisado");
    await button(w, "Aprobar")!.trigger("click");
    await flushPromises();

    expect(api.approveDocument).toHaveBeenCalledWith(DOC_ID, {
      acknowledged: ["linea_no_cuadra"],
      customer_id: null,
    });
    expect(w.text()).toContain("Aprobado. Ya cuenta para tus consultas.");
  });

  it("un posible duplicado se acepta con «No es el mismo» req('RF-IN-05')", async () => {
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [reason({ code: "posible_duplicado", field: null })],
      }),
    );
    api.approveDocument.mockResolvedValue({ ok: true, data: detail({ status: "approved" }) });

    const card = w.get('[data-reason="posible_duplicado"]');
    expect(card.text()).toContain("Ya tienes otro documento del mismo emisor");
    expect(card.get("label").text()).toBe("No es el mismo");
    await card.get('input[type="checkbox"]').setValue(true);
    await button(w, "Aprobar")!.trigger("click");
    await flushPromises();

    expect(api.approveDocument).toHaveBeenCalledWith(DOC_ID, {
      acknowledged: ["posible_duplicado"],
      customer_id: null,
    });
  });

  it("varios contenido_sospechoso (uno por página) no repiten la clave req('RF-IN-05')", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [
          reason({ code: "contenido_sospechoso", field: null }),
          reason({ code: "contenido_sospechoso", field: null }),
        ],
        suspicious_content: [
          { source: "text", page: 1 },
          { source: "text", page: 2 },
        ],
      }),
    );

    expect(w.findAll('[data-reason="contenido_sospechoso"]')).toHaveLength(2);
    expect(w.findAll('[data-reason] input[type="checkbox"]')).toHaveLength(1);
    expect(w.text()).toContain("Lo he mirado y lo dejo así (los 2 avisos de este tipo)");
    expect(warn.mock.calls.flat().join(" ")).not.toContain("Duplicate keys");
    warn.mockRestore();
  });
});

describe("DocumentReviewView: aprobación bloqueada", () => {
  it("el 409 lista lo pendiente y lleva el foco a la alerta req('RF-IN-05')", async () => {
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [reason({ code: "falta_dato", severity: "blocking", field: "number" })],
      }),
    );
    api.approveDocument.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.approvalBlocked,
      pendingReasons: [{ code: "falta_dato", severity: "blocking", field: "number" }],
    });

    await button(w, "Aprobar")!.trigger("click");
    await flushPromises();

    const alert = w.get('[data-testid="approve-blocked"]');
    expect(alert.text()).toContain("No se puede aprobar todavía");
    expect(alert.findAll("li")).toHaveLength(1);
    expect(alert.text()).toContain("Falta un dato imprescindible");
    expect(document.activeElement).toBe(alert.element);
  });
});

describe("DocumentReviewView: guardar", () => {
  it("el 422 marca cada campo con su error req('RF-IN-06')", async () => {
    const { w } = await open(detail({ status: "needs_review" }));
    api.correctExtraction.mockResolvedValue({
      ok: false,
      status: 422,
      type: PROBLEM.invalidData,
      errors: [{ loc: ["body", "number"], msg: "Número no válido", type: "value_error" }],
    });

    await w.get('[data-field="number"] input').setValue("???");
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();

    expect(w.get('[data-field="number"]').text()).toContain("Número no válido");
    expect(w.get('[data-testid="review-message"]').text()).toContain(
      "No se han guardado los cambios",
    );
    // Los cambios del usuario siguen en el formulario.
    expect((w.get('[data-field="number"] input').element as HTMLInputElement).value).toBe("???");
  });

  it("vaciar el asunto lo envía como null y se muestra el existente req('RF-IN-06')", async () => {
    const base = detail({ status: "needs_review" });
    base.extraction!.values.subject = "Reforma del baño";
    const { w } = await open(base);
    const input = w.get('[data-field="subject"] input');
    expect((input.element as HTMLInputElement).value).toBe("Reforma del baño");
    api.correctExtraction.mockResolvedValue({ ok: true, data: detail({ status: "ready" }) });

    await input.setValue("");
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();

    expect(api.correctExtraction.mock.calls[0]![1].subject).toBeNull();
  });

  it("el 422 del asunto (largo o con caracteres de control) se enseña req('RF-IN-06')", async () => {
    const { w } = await open(detail({ status: "needs_review" }));
    api.correctExtraction.mockResolvedValueOnce({
      ok: false,
      status: 422,
      type: PROBLEM.invalidData,
      errors: [{ loc: ["body", "subject"], msg: "Demasiado largo", type: "string_too_long" }],
    });
    await w.get('[data-field="subject"] input').setValue("Obra");
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();
    expect(w.get('[data-field="subject"]').text()).toContain("Demasiado largo");

    api.correctExtraction.mockResolvedValueOnce({
      ok: false,
      status: 422,
      type: PROBLEM.extractionInvalid,
    });
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();
    expect(w.get('[data-testid="review-message"]').text()).toContain(
      "No se han guardado los cambios",
    );
  });

  it("guardar con éxito aplica el detalle devuelto req('RF-IN-06')", async () => {
    const { w } = await open(detail({ status: "needs_review" }));
    api.correctExtraction.mockResolvedValue({ ok: true, data: detail({ status: "ready" }) });

    await w.get('[data-field="number"] input').setValue("F-2");
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();

    expect(api.correctExtraction).toHaveBeenCalledOnce();
    expect(w.text()).toContain("Cambios guardados");
  });
});

describe("DocumentReviewView: salir con cambios sin guardar", () => {
  it("avisa, deja seguir editando y deja salir si se confirma req('RF-IN-06')", async () => {
    const { w, router } = await open(detail({ status: "needs_review" }));
    await w.get('[data-field="number"] input').setValue("F-9");

    const first = router.push({ name: "documents" });
    await flushPromises();
    const dialog = w.get('[role="dialog"]');
    expect(dialog.text()).toContain("Tienes cambios sin guardar");

    await button(w, "Seguir editando")!.trigger("click");
    await first;
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("document-review");
    expect(w.find('[role="dialog"]').exists()).toBe(false);

    const second = router.push({ name: "documents" });
    await flushPromises();
    await button(w, "Salir sin guardar")!.trigger("click");
    await second;
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("documents");
  });

  it("sin cambios no avisa req('RF-IN-06')", async () => {
    const { router } = await open(detail({ status: "needs_review" }));
    await router.push({ name: "documents" });
    expect(router.currentRoute.value.name).toBe("documents");
  });
});

describe("DocumentReviewView: excluir", () => {
  it("un aprobado pide confirmación y se puede deshacer req('RF-IN-07')", async () => {
    const { w } = await open(detail({ status: "approved", approved_at: "2026-11-26T10:00:00Z" }));
    api.excludeDocument.mockResolvedValue({ ok: true, data: detail({ status: "excluded" }) });
    api.reopenDocument.mockResolvedValue({ ok: true, data: detail({ status: "needs_review" }) });

    await button(w, "Excluir")!.trigger("click");
    expect(w.get('[role="dialog"]').text()).toContain("Quitar del histórico");
    expect(api.excludeDocument).not.toHaveBeenCalled();

    // Cancelar no excluye.
    await button(w, "Cancelar")!.trigger("click");
    expect(w.find('[role="dialog"]').exists()).toBe(false);
    expect(api.excludeDocument).not.toHaveBeenCalled();

    await button(w, "Excluir")!.trigger("click");
    const confirm = w
      .findAll('[role="dialog"] button')
      .find((b) => b.text() === "Quitar del histórico");
    await confirm!.trigger("click");
    await flushPromises();
    expect(api.excludeDocument).toHaveBeenCalledWith(DOC_ID);
    expect(w.get('[data-testid="review-message"]').text()).toContain(
      "Excluido. No cuenta para nada.",
    );

    await button(w, "Deshacer")!.trigger("click");
    await flushPromises();
    expect(api.reopenDocument).toHaveBeenCalledWith(DOC_ID);
  });

  it("un documento sin aprobar se excluye sin confirmación req('RF-IN-07')", async () => {
    const { w } = await open(detail({ status: "needs_review" }));
    api.excludeDocument.mockResolvedValue({ ok: true, data: detail({ status: "excluded" }) });

    await button(w, "Excluir")!.trigger("click");
    await flushPromises();

    expect(w.find('[role="dialog"]').exists()).toBe(false);
    expect(api.excludeDocument).toHaveBeenCalledOnce();
  });
});

describe("DocumentReviewView: borrar", () => {
  const discarded = () => detail({ status: "discarded", discarded_as: "parte_de_trabajo" });
  const confirm = async (w: VueWrapper) => {
    await button(w, "Borrar documento")!.trigger("click");
    await w.get('[data-testid="sheet-confirm"]').trigger("click");
    await flushPromises();
  };

  it("un descartado pide confirmación, se borra y vuelve a la lista req('RN-08') req('RF-IN-02')", async () => {
    const { w, router } = await open(discarded());
    const store = useDocumentsStore();
    store.items = [summary(DOC_ID), summary("otro")];
    api.deleteDocument.mockResolvedValue({ ok: true, data: null });

    await button(w, "Borrar documento")!.trigger("click");
    expect(w.get('[role="dialog"]').text()).toContain(
      "Se borran el documento y su PDF. No se puede deshacer.",
    );
    await button(w, "Cancelar")!.trigger("click");
    expect(w.find('[role="dialog"]').exists()).toBe(false);
    expect(api.deleteDocument).not.toHaveBeenCalled();

    await confirm(w);
    expect(api.deleteDocument).toHaveBeenCalledExactlyOnceWith(DOC_ID);
    expect(router.currentRoute.value.name).toBe("documents");
    expect(store.items.map((d) => d.id)).toEqual(["otro"]);
  });

  it("solo se ofrece en un descartado o un fallido, y no en solo lectura req('RN-08') req('RN-12')", async () => {
    for (const status of ["needs_review", "ready", "approved", "excluded"] as const) {
      const { w } = await open(detail({ status }));
      expect(button(w, "Borrar documento"), status).toBeUndefined();
      w.unmount();
    }
    const { w } = await open(detail({ status: "failed", failure: "encrypted" }));
    expect(button(w, "Borrar documento")).toBeDefined();
    useDocumentsStore().readOnly = true;
    await flushPromises();
    expect(button(w, "Borrar documento")).toBeUndefined();
  });

  it("si falla, sigue en la ficha y lo dice req('RN-08')", async () => {
    const { w, router } = await open(discarded());
    api.deleteDocument.mockRejectedValue(new TypeError("sin red"));

    await confirm(w);

    expect(router.currentRoute.value.name).toBe("document-review");
    expect(w.text()).toContain("No se ha podido completar la acción");
    expect(button(w, "Borrar documento")).toBeDefined();
  });

  it("si en otra pestaña ha vuelto a leerse, enseña cómo está ahora req('RN-08')", async () => {
    const { w } = await open(discarded());
    api.deleteDocument.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.documentStateChange,
    });
    api.getDocument.mockResolvedValue({ ok: true, data: detail({ status: "ready" }) });

    await confirm(w);

    expect(button(w, "Borrar documento")).toBeUndefined();
    expect(button(w, "Aprobar")).toBeDefined();
  });
});

describe("DocumentReviewView: solo lectura", () => {
  it("el problema suscripcion-inactiva oculta las acciones y avisa req('RN-12')", async () => {
    const { w } = await open(
      detail({
        status: "needs_review",
        review_reasons: [reason({ field: "lines[0].amount" })],
      }),
    );
    expect(w.find('[data-reason] input[type="checkbox"]').exists()).toBe(true);
    api.approveDocument.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });

    await button(w, "Aprobar")!.trigger("click");
    await flushPromises();

    expect(w.text()).toContain("Tu suscripción ha terminado");
    for (const label of ["Aprobar", "Guardar cambios", "Excluir"]) {
      expect(button(w, label)).toBeUndefined();
    }
    expect(w.find('[data-reason] input[type="checkbox"]').exists()).toBe(false);
    expect(w.text()).not.toContain("No se ha podido completar la acción");
  });

  it("al guardar o reabrir con la suscripción inactiva ocurre lo mismo req('RN-12')", async () => {
    const { w } = await open(detail({ status: "needs_review" }));
    api.correctExtraction.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });

    await w.get('[data-field="number"] input').setValue("F-3");
    await button(w, "Guardar cambios")!.trigger("click");
    await flushPromises();

    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(button(w, "Guardar cambios")).toBeUndefined();
    expect(useDocumentsStore().readOnly).toBe(true);
  });

  it("un excluido no ofrece «Volver a revisar» sin suscripción req('RN-12')", async () => {
    const { w } = await open(detail({ status: "excluded" }));
    expect(button(w, "Volver a revisar")).toBeDefined();
    useDocumentsStore().readOnly = true;
    await flushPromises();

    expect(button(w, "Volver a revisar")).toBeUndefined();
    expect(w.text()).toContain("Tu suscripción ha terminado");
  });
});

describe("DocumentReviewView: cargando, sin conexión y fallo (docs/11 §13.1)", () => {
  it("distingue la falta de red del fallo y deja reintentar req('RNF-08')", async () => {
    const { w } = await open(detail());
    w.unmount();
    api.getDocument.mockRejectedValue(new TypeError("red"));
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/documentos", name: "documents", component: { template: "<div />" } },
        { path: "/documentos/:id", name: "document-review", component: DocumentReviewView },
      ],
    });
    await router.push(`/documentos/${DOC_ID}`);
    wrapper = mount(DocumentReviewView, { global: { plugins: [router] } });
    expect(wrapper.find("[data-testid=skeleton]").exists()).toBe(true);
    await flushPromises();
    expect(wrapper.text()).toContain("Sin conexión.");
    api.getDocument.mockResolvedValue({ ok: false, status: 500 });
    await button(wrapper, "Volver a intentarlo")!.trigger("click");
    await flushPromises();
    expect(wrapper.text()).not.toContain("Sin conexión.");
    expect(wrapper.get("[role=alert]").text()).not.toBe("");
  });

  it("si solo falla el PDF, se pide otra vez sin perder lo corregido req('RF-IN-06') req('RNF-08')", async () => {
    const { w } = await open(detail());
    expect(w.text()).toContain("No se ha podido cargar el documento original.");
    const number = w.findAll("input").find((i) => i.element.value === "F-1")!;
    await number.setValue("F-2");
    api.getDocumentFile.mockRejectedValueOnce(new TypeError("red"));
    await button(w, "Volver a intentarlo")!.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Sin conexión. Se cargará cuando vuelva.");
    expect(api.getDocument).toHaveBeenCalledTimes(1);
    expect(number.element.value).toBe("F-2");
  });
});
