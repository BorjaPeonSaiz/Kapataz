// Dobles del navegador para descargar y compartir un PDF (solo los usan las pruebas).
import { vi } from "vitest";

interface Options {
  /** Si el navegador sabe compartir ficheros. */
  share: boolean;
  /** Nombre del `DOMException` con el que falla `navigator.share`. */
  failWith?: string;
  /** Se llama justo antes de compartir o descargar, para comprobar el orden. */
  onDeliver?: () => void;
}

/** `downloads` y `shared` recogen el nombre de cada fichero entregado. */
export function stubPdfDevice(options: Options) {
  const device = { downloads: [] as string[], shared: [] as string[], options };
  // Se pisan en el propio `navigator`: jsdom no deja sustituir el objeto entero.
  const define = (name: string, value: unknown) =>
    Object.defineProperty(navigator, name, { value, configurable: true });
  define("canShare", options.share ? () => true : undefined);
  define(
    "share",
    options.share
      ? async (data: ShareData) => {
          device.options.onDeliver?.();
          if (device.options.failWith) throw new DOMException("no", device.options.failWith);
          device.shared.push(data.files![0]!.name);
        }
      : undefined,
  );
  URL.createObjectURL = vi.fn(() => "blob:pdf");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    device.options.onDeliver?.();
    device.downloads.push(this.download);
  });
  return device;
}
