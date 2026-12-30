// Instalar la app (RF-MO-01, docs/11 §11). Android y el escritorio dejan ofrecerlo con un botón; en
// iPhone y iPad solo se puede explicar el camino.
import { computed, ref, shallowRef } from "vue";

/** Solo existe en Chromium, y TypeScript no lo trae. */
type InstallPrompt = Event & { prompt: () => Promise<void> };

const SUGGESTED = "kapataz.installSuggested";

const prompt = shallowRef<InstallPrompt | null>(null);
const installed = ref(isStandalone());

/** La sugerencia está a la vista. */
export const suggesting = ref(false);

/** Cómo se instala aquí; nulo si ya lo está o si el navegador no puede. */
export const installWay = computed<"button" | "ios" | null>(() => {
  if (installed.value) return null;
  if (prompt.value) return "button";
  return isIos() ? "ios" : null;
});

function isStandalone(): boolean {
  const ios = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return ios || window.matchMedia?.("(display-mode: standalone)")?.matches === true;
}

function isIos(): boolean {
  // Un iPad dice que es un Mac, pero ningún Mac tiene pantalla táctil.
  return (
    /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)
  );
}

/** El navegador lo ofrece una sola vez, al cargar la página: hay que escucharlo desde el arranque. */
export function listenForInstall() {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    prompt.value = event as InstallPrompt;
  });
  window.addEventListener("appinstalled", () => {
    installed.value = true;
    prompt.value = null;
    suggesting.value = false;
  });
}

/** Abre el diálogo del navegador. Cada ofrecimiento sirve una vez. */
export async function install(): Promise<void> {
  const current = prompt.value;
  if (!current) return;
  suggesting.value = false;
  prompt.value = null;
  await current.prompt();
}

/** Tras el primer presupuesto enviado o la primera factura emitida, una sola vez por dispositivo. */
export function suggestInstall() {
  if (installWay.value !== "button") return;
  try {
    if (localStorage.getItem(SUGGESTED)) return;
    localStorage.setItem(SUGGESTED, "1");
  } catch {
    // Sin dónde apuntarlo saldría cada vez: mejor ninguna.
    return;
  }
  suggesting.value = true;
}
