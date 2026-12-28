// Envío de un formulario del acceso: ocupado, mensaje de error y espera por demasiados intentos
// (docs/11 §5.3). La espera se dice una vez, en texto: no es una cuenta atrás.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { useHold } from "./useHold";

// Si el 429 no trae `Retry-After`: la primera espera del servidor.
const DEFAULT_WAIT_SECONDS = 60;

export function useAccessForm({ offerRecovery = false } = {}) {
  const { t } = useI18n();
  const busy = ref(false);
  const error = ref("");
  const waitText = ref("");
  const { held: waiting, hold } = useHold();

  function waitFor(seconds: number) {
    hold(seconds);
    const time =
      seconds < 60
        ? t("account.wait.seconds", { count: seconds }, seconds)
        : t("account.wait.minutes", { count: Math.ceil(seconds / 60) }, Math.ceil(seconds / 60));
    waitText.value = t(offerRecovery ? "account.wait.orRecover" : "account.wait.message", { time });
  }

  /**
   * Envía, salvo que ya se esté enviando o haya que esperar. Los problemas de `known` los
   * explica la pantalla; los demás salen en `message`.
   */
  async function send<T>(
    run: () => Promise<ApiResult<T>>,
    known: Partial<Record<string, () => void>> = {},
  ): Promise<boolean> {
    if (busy.value || waiting.value) return false;
    busy.value = true;
    error.value = "";
    try {
      const r = await run();
      if (r.ok) return true;
      const explain = r.type ? known[r.type] : undefined;
      if (r.type === PROBLEM.tooManyAttempts) waitFor(r.retryAfter ?? DEFAULT_WAIT_SECONDS);
      else if (explain) explain();
      else error.value = t(r.offline ? "errors.network" : problemMessageKey(r));
    } finally {
      busy.value = false;
    }
    return false;
  }

  const message = computed(() => (waiting.value ? waitText.value : error.value));
  return { busy, waiting, message, send };
}
