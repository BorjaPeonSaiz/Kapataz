import { beforeEach, describe, expect, it, vi } from "vitest";

const getDocument = vi.hoisted(() => vi.fn());
const workerOptions = vi.hoisted(() => ({ workerSrc: "" }));
vi.mock("pdfjs-dist", () => ({ getDocument, GlobalWorkerOptions: workerOptions }));
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "/assets/pdf.worker.js" }));

import { closePdf, highlightBox, openPdf, SAFE_DOCUMENT_OPTIONS } from "./pdf";

describe("pdf.js", () => {
  beforeEach(() => getDocument.mockReset());

  it("abre el PDF con un worker propio y sin funciones activas req('RF-IN-06')", async () => {
    getDocument.mockReturnValue({ promise: Promise.resolve({ numPages: 1 }) });
    const original = new Uint8Array([1, 2, 3]).buffer;
    await openPdf(original);
    expect(workerOptions.workerSrc).toBe("/assets/pdf.worker.js");
    expect(workerOptions.workerSrc).not.toMatch(/^https?:/);
    const opts = getDocument.mock.calls[0]![0];
    expect(opts).toMatchObject(SAFE_DOCUMENT_OPTIONS);
    expect(opts.enableXfa).toBe(false);
    expect(opts.useWasm).toBe(false);
    expect(opts.useWorkerFetch).toBe(false);
    // Sin URL: el contenido sale de los bytes ya descargados, nunca de una dirección del PDF.
    expect(opts.url).toBeUndefined();
    // pdf.js transfiere el buffer al worker: el original queda intacto.
    expect(original.byteLength).toBe(3);
  });

  it("closePdf libera la tarea de carga y tolera null req('RF-IN-06')", () => {
    const destroy = vi.fn();
    closePdf({ loadingTask: { destroy } } as never);
    closePdf(null);
    expect(destroy).toHaveBeenCalledOnce();
  });

  it("la caja de resaltado escala los puntos PDF a píxeles req('RF-IN-06')", () => {
    const box = highlightBox({ page: 1, x0: 50, top: 100, x1: 150, bottom: 120 }, 1.5);
    expect(box).toEqual({ left: "75px", top: "150px", width: "150px", height: "30px" });
    const margin = highlightBox({ page: 1, x0: 50, top: 100, x1: 150, bottom: 120 }, 1, 4);
    expect(margin).toEqual({ left: "46px", top: "96px", width: "108px", height: "28px" });
  });
});
