// Carga de pdf.js. Todo el módulo se importa con import() para que la librería y su worker
// queden fuera del JS inicial (solo se descargan al abrir una revisión).
//
// El contenido del PDF es dato no confiable (CLAUDE.md): se pinta en un canvas y nada más.
// Sin capa de anotaciones (ni enlaces ni formularios), sin capa de texto, sin XFA, sin WASM
// ni fetch desde el worker, y sin ejecutar scripts (el visor de pdf.js que los lanzaría no
// se usa; el sandbox QuickJS vive en un fichero aparte que aquí no se carga).
import type { PDFDocumentProxy } from "pdfjs-dist";
import type { FieldLocation } from "./api";

export type { PDFDocumentProxy };

let pdfjs: Promise<typeof import("pdfjs-dist")> | null = null;

function loadPdfjs() {
  pdfjs ??= (async () => {
    const [lib, worker] = await Promise.all([
      import("pdfjs-dist"),
      // Worker empaquetado por Vite (URL propia, cubierta por `worker-src 'self'`); nada de CDN.
      import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
    ]);
    lib.GlobalWorkerOptions.workerSrc = worker.default;
    return lib;
  })();
  return pdfjs;
}

/** Opciones de seguridad de getDocument, aparte para poder comprobarlas en las pruebas. */
export const SAFE_DOCUMENT_OPTIONS = {
  enableXfa: false,
  useWasm: false,
  useWorkerFetch: false,
  stopAtErrors: false,
  isOffscreenCanvasSupported: false,
} as const;

export async function openPdf(data: ArrayBuffer): Promise<PDFDocumentProxy> {
  const lib = await loadPdfjs();
  // pdf.js se queda con el buffer (lo transfiere al worker): se le pasa una copia.
  return lib.getDocument({ data: new Uint8Array(data.slice(0)), ...SAFE_DOCUMENT_OPTIONS }).promise;
}

/** `AnnotationMode.DISABLE` (0): ni enlaces ni formularios en el render. */
export const ANNOTATIONS_DISABLED = 0;

/**
 * Caja de resaltado en píxeles CSS para una página pintada a `scale` píxeles por punto,
 * con un margen opcional alrededor de la caja del campo.
 */
export function highlightBox(loc: FieldLocation, scale: number, margin = 0) {
  return {
    left: `${loc.x0 * scale - margin}px`,
    top: `${loc.top * scale - margin}px`,
    width: `${(loc.x1 - loc.x0) * scale + 2 * margin}px`,
    height: `${(loc.bottom - loc.top) * scale + 2 * margin}px`,
  };
}

/** Libera el documento y el worker (el destructor vive en la tarea de carga). */
export function closePdf(pdf: PDFDocumentProxy | null | undefined): void {
  void pdf?.loadingTask.destroy();
}
