// El service worker y sus versiones nuevas (RF-MO-04, ADR-027). La nueva se queda esperando hasta
// que alguien pulsa «Actualizar». El registro que trae vite-plugin-pwa no sirve: al activarla
// recarga todas las pestañas, también la que tiene algo a medio escribir.
import { ref } from "vue";

const CHECK_EVERY_MS = 60 * 60 * 1000;
const TAKEOVER_WAIT_MS = 3_000;
const INSTALL_WAIT_MS = 20_000;

/** Hay una versión nueva esperando, o ya la ha activado otra pestaña. */
export const updateReady = ref(false);

let registration: ServiceWorkerRegistration | null = null;

/** Se puede sustituir en las pruebas, porque jsdom no navega. */
export const page = {
  replace(path: string) {
    window.location.replace(path);
  },
  reload() {
    window.location.reload();
  },
};

const within = (ms: number, done: Promise<unknown>) =>
  Promise.race([done, new Promise((resolve) => setTimeout(resolve, ms))]);

/** Cuando el service worker que se está instalando acaba, bien o mal. */
function settled(worker: ServiceWorker): Promise<void> {
  return new Promise((resolve) => {
    const check = () => {
      if (worker.state !== "installing") resolve();
    };
    worker.addEventListener("statechange", check);
    check();
  });
}

export async function startUpdates(): Promise<void> {
  if (!("serviceWorker" in navigator)) return;
  const container = navigator.serviceWorker;
  // Otra pestaña ha activado la nueva: esta sigue con la de antes hasta que se recargue.
  container.addEventListener("controllerchange", () => (updateReady.value = true));
  try {
    registration = await container.register("/sw.js");
  } catch {
    // Sin service worker la app funciona igual; solo no abre sin conexión.
    return;
  }
  const current = registration;
  const announce = async () => {
    if (current.installing) await settled(current.installing);
    // Sin otra activa es la primera instalación, no una versión nueva.
    if (current.waiting && current.active) updateReady.value = true;
  };
  current.addEventListener("updatefound", () => void announce());
  // Puede estar esperando desde antes, o a medio instalar: su `updatefound` ya pasó.
  void announce();

  // El navegador solo la busca al navegar, y la app instalada puede pasar días abierta.
  let checkedAt = Date.now();
  const check = () => {
    if (document.visibilityState !== "visible" || Date.now() - checkedAt < CHECK_EVERY_MS) return;
    checkedAt = Date.now();
    current.update().catch(() => undefined);
  };
  document.addEventListener("visibilitychange", check);
  setInterval(check, CHECK_EVERY_MS);
}

/** Activa la versión que espera; después hay que recargar. */
export async function activateUpdate(): Promise<void> {
  const waiting = registration?.waiting;
  if (!waiting) return;
  const taken = new Promise((resolve) =>
    navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true }),
  );
  waiting.postMessage({ type: "SKIP_WAITING" });
  // Una página recargada a la fuerza no tiene service worker y no se entera del cambio.
  await within(TAKEOVER_WAIT_MS, taken);
}

/**
 * Recarga con lo último que haya desplegado. Una recarga normal devuelve la versión guardada, que
 * no sirve a quien recarga porque la suya se ha quedado vieja.
 */
export async function reloadLatest(): Promise<void> {
  try {
    await registration?.update();
    if (registration?.installing) await within(INSTALL_WAIT_MS, settled(registration.installing));
  } catch {
    // Sin red o sin poder buscarla: se recarga con lo que haya.
  }
  await activateUpdate();
  page.reload();
}
