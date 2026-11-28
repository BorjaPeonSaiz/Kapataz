import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

const pdf = vi.hoisted(() => ({ openPdf: vi.fn(), closePdf: vi.fn() }));
vi.mock("./pdf", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./pdf")>()),
  openPdf: pdf.openPdf,
  closePdf: pdf.closePdf,
}));

import PdfViewer from "./PdfViewer.vue";

const render = vi.fn<(p: unknown) => { promise: Promise<void>; cancel: () => void }>(() => ({
  promise: Promise.resolve(),
  cancel: () => {},
}));
function fakeDoc(numPages: number) {
  return {
    numPages,
    getPage: async () => ({
      getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale }),
      render,
    }),
  };
}
const file = new Blob(["%PDF-1.7"], { type: "application/pdf" });

describe("PdfViewer", () => {
  beforeEach(() => {
    pdf.openPdf.mockReset();
    pdf.closePdf.mockReset();
    render.mockClear();
  });

  it("pinta la página actual en un canvas, sin capa de anotaciones req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(2));
    const w = mount(PdfViewer, { props: { file } });
    await flushPromises();
    expect(w.findAll("canvas")).toHaveLength(1);
    expect(w.get("[data-testid=pdf-page]").text()).toBe("Página 1 de 2");
    expect(render).toHaveBeenCalledTimes(1);
    // AnnotationMode.DISABLE: el contenido del PDF es dato, no se activan enlaces ni formularios.
    expect(render.mock.calls[0]![0]).toMatchObject({ annotationMode: 0 });
    expect(w.emitted("loaded")).toEqual([[2]]);
  });

  it("cambia de página con los botones y respeta los límites req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(2));
    const w = mount(PdfViewer, { props: { file } });
    await flushPromises();
    expect(w.get("button[aria-label='Página anterior']").attributes("disabled")).toBeDefined();
    await w.get("button[aria-label='Página siguiente']").trigger("click");
    await flushPromises();
    expect(w.get("[data-testid=pdf-page]").text()).toBe("Página 2 de 2");
    expect(w.get("button[aria-label='Página siguiente']").attributes("disabled")).toBeDefined();
    expect(render).toHaveBeenCalledTimes(2);
  });

  it("dibuja las marcas solo en su página, con la activa distinta req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(2));
    const marks = [
      {
        key: "total",
        n: 1,
        location: { page: 2, x0: 10, top: 20, x1: 110, bottom: 40 },
        active: true,
      },
      {
        key: "number",
        n: 2,
        location: { page: 1, x0: 0, top: 0, x1: 10, bottom: 10 },
        active: false,
      },
    ];
    const w = mount(PdfViewer, { props: { file, marks, page: 2 } });
    await flushPromises();
    const found = w.findAll("[data-testid=pdf-mark]");
    expect(found).toHaveLength(1);
    expect(found[0]!.attributes("aria-hidden")).toBe("true");
    expect(found[0]!.attributes("data-active")).toBe("true");
    expect(found[0]!.text()).toBe("1");
  });

  it("sin marcas no hay resaltado req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(1));
    const w = mount(PdfViewer, { props: { file } });
    await flushPromises();
    expect(w.find("[data-testid=pdf-mark]").exists()).toBe(false);
  });

  it("un PDF que no se puede abrir muestra el error y lo emite req('RF-IN-06')", async () => {
    pdf.openPdf.mockRejectedValue(new Error("corrupto"));
    const w = mount(PdfViewer, { props: { file } });
    await flushPromises();
    expect(w.find("[role=alert]").exists()).toBe(true);
    expect(w.emitted("error")).toHaveLength(1);
  });

  it("un cambio de tamaño sin cambio de ancho útil no repinta, y uno de ancho sí req('RF-IN-06')", async () => {
    let notify: () => void = () => {};
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: () => void) {
          notify = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      pdf.openPdf.mockResolvedValue(fakeDoc(1));
      const w = mount(PdfViewer, { props: { file } });
      await flushPromises();
      expect(render).toHaveBeenCalledTimes(1);
      // Solo cambia el alto (aparece o desaparece la barra de scroll): mismo ancho útil.
      notify();
      await flushPromises();
      expect(render).toHaveBeenCalledTimes(1);
      // Cambia el ancho útil: se repinta una vez.
      Object.defineProperty(w.get("[role=region]").element, "clientWidth", {
        configurable: true,
        value: 300,
      });
      notify();
      await flushPromises();
      expect(render).toHaveBeenCalledTimes(2);
      notify();
      await flushPromises();
      expect(render).toHaveBeenCalledTimes(2);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("«Ajustar al ancho» está desactivado con zoom 1 y activo tras acercar req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(1));
    const w = mount(PdfViewer, { props: { file } });
    await flushPromises();
    const fit = () => w.findAll("button").find((b) => b.text() === "Ajustar al ancho")!;
    const zoomIn = w.findAll("button").find((b) => b.text() === "Acercar")!;
    expect(fit().attributes("disabled")).toBeDefined();
    await zoomIn.trigger("click");
    await flushPromises();
    expect(fit().attributes("disabled")).toBeUndefined();
    await fit().trigger("click");
    await flushPromises();
    expect(fit().attributes("disabled")).toBeDefined();
  });

  it("muestra el estado de carga y libera el documento al desmontar req('RF-IN-06')", async () => {
    pdf.openPdf.mockResolvedValue(fakeDoc(1));
    const w = mount(PdfViewer, { props: { file } });
    expect(w.find("[role=status]").exists()).toBe(true);
    await flushPromises();
    w.unmount();
    expect(pdf.closePdf).toHaveBeenCalled();
  });
});
