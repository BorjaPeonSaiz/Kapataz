// El PDF de un presupuesto: pedirlo con la sesión, descargarlo o abrir el menú de compartir del
// sistema (docs/07 §6, RF-PR-08). Aquí no se envía nada al cliente ni se cambia el estado.
import { onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { online } from "@/lib/online";
import { useQuotesStore } from "@/stores/quotes";
import { failedState, type ApiResult } from "@/api/result";
import { getQuotePdf } from "./api";

export type DeliveryMode = "share" | "download";
/**
 * Lo que hay que contar después de compartir:
 * - `cancelled`: la persona cerró el menú sin elegir (`AbortError`);
 * - `tap`: el navegador ya no acepta el gesto y hace falta otro toque (`NotAllowedError`, iOS);
 * - `failed`: no se ha podido abrir el menú por otra causa.
 */
export type DeliveryNotice = "cancelled" | "tap" | "failed" | null;

const PDF_TYPE = "application/pdf";

/** El número y, desde la versión 2, `-v{n}`: sin datos del cliente. */
export function pdfFilename(number: string, version: number): string {
  return version > 1 ? `${number}-v${version}.pdf` : `${number}.pdf`;
}

/** Si este navegador puede compartir un fichero PDF con el menú del sistema. */
export function canSharePdf(): boolean {
  if (typeof navigator.canShare !== "function" || typeof navigator.share !== "function") {
    return false;
  }
  try {
    return navigator.canShare({ files: [new File([""], "p.pdf", { type: PDF_TYPE })] });
  } catch {
    return false;
  }
}

export function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  // Safari necesita la URL viva un momento después del clic.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

type PdfFetcher = (id: string, version?: number) => Promise<ApiResult<Blob>>;

/** Por defecto, el PDF de un presupuesto; las facturas pasan el suyo. */
export function usePdfDelivery(fetchPdf: PdfFetcher = getQuotePdf) {
  const quotes = useQuotesStore();
  const blob = shallowRef<Blob | null>(null);
  const state = ref<"idle" | "loading" | "ready" | "error" | "offline">("idle");
  const notice = ref<DeliveryNotice>(null);
  let seq = 0;
  let last: [id: string, version?: number] | null = null;
  onBeforeUnmount(() => seq++);
  watch(online, (now) => {
    if (now && state.value === "offline" && last) void load(...last);
  });

  /** Olvida el PDF cargado: se ha cambiado de presupuesto o de versión. */
  function reset() {
    seq++;
    blob.value = null;
    state.value = "idle";
    notice.value = null;
  }

  /** Pide el PDF al servidor. Una respuesta vieja no pisa a una nueva. */
  async function load(id: string, version?: number): Promise<boolean> {
    const mine = ++seq;
    last = [id, version];
    state.value = "loading";
    blob.value = null;
    const r = quotes.observe(await fetchPdf(id, version));
    if (mine !== seq) return false;
    if (!r.ok) {
      state.value = failedState(r);
      return false;
    }
    blob.value = r.data;
    state.value = "ready";
    return true;
  }

  /** Descarga el PDF cargado o abre el menú de compartir. Sin PDF no hace nada. */
  async function deliver(mode: DeliveryMode, name: string): Promise<void> {
    const content = blob.value;
    if (!content) return;
    notice.value = null;
    if (mode === "download") {
      download(content, name);
      return;
    }
    try {
      await navigator.share({ files: [new File([content], name, { type: PDF_TYPE })] });
    } catch (error) {
      const cause = error instanceof Error || error instanceof DOMException ? error.name : "";
      notice.value =
        cause === "AbortError" ? "cancelled" : cause === "NotAllowedError" ? "tap" : "failed";
    }
  }

  return { blob, state, notice, load, deliver, reset };
}
