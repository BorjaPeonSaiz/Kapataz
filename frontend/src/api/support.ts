// Pide la dirección de soporte al abrir la app, también sin sesión: quien pierde el móvil y los
// códigos no puede entrar (K6). Si no llega, se pide otra vez al rato o al volver la conexión. Una
// app abierta durante días la renueva al volver a ella: puede haber cambiado.
import { onScopeDispose, watch } from "vue";
import { online } from "@/lib/online";
import { supportEmail } from "@/lib/support";
import { api } from "./client";
import { call } from "./result";

export const RETRY_MS = 30_000;
export const RENEW_MS = 60 * 60_000;

export function keepSupportLoaded() {
  let loadedAt: number | null = null;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function load() {
    clearTimeout(timer);
    const fresh = loadedAt !== null && Date.now() - loadedAt < RENEW_MS;
    if (!online.value || fresh || document.hidden) return;
    const r = await call(() => api.GET("/api/auth/support"));
    if (r.ok) {
      loadedAt = Date.now();
      supportEmail.value = r.data.email;
    } else if (!stopped) timer = setTimeout(load, RETRY_MS);
  }

  watch(online, load, { immediate: true });
  document.addEventListener("visibilitychange", load);
  onScopeDispose(() => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", load);
  });
}
