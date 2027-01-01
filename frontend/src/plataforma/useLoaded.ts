// Los datos de una pantalla de la zona: cargando, con fallo o listos.
import { onMounted, ref, shallowRef } from "vue";
import { failedState, type ApiResult } from "@/api/result";
import { getOverview, getSettings, type Settings } from "./api";

export function useLoaded<T>(fetchData: () => Promise<ApiResult<T>>) {
  const data = shallowRef<T | null>(null);
  const state = ref<"loading" | "offline" | "error">("loading");
  let seq = 0;

  async function load() {
    const mine = ++seq;
    // Al recargar no se queda lo de antes: si falla, se ve el fallo y no un dato viejo.
    data.value = null;
    state.value = "loading";
    const r = await fetchData();
    if (mine !== seq) return;
    if (r.ok) data.value = r.data;
    else state.value = failedState(r);
  }
  onMounted(load);
  return { data, state, load };
}

/** Los ajustes y cuántas cuentas hay: toda hoja de cambio dice a cuántas afecta (docs/11 §12). */
export const useSettings = () =>
  useLoaded<{ settings: Settings; accounts: number }>(async () => {
    const [settings, overview] = await Promise.all([getSettings(), getOverview()]);
    if (!settings.ok) return settings;
    if (!overview.ok) return overview;
    const { standard_accounts, courtesy_accounts } = overview.data;
    return {
      ok: true,
      data: { settings: settings.data, accounts: standard_accounts + courtesy_accounts },
    };
  });
