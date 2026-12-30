// Aviso de IA (RNF-01, S6-13, docs/11 §4.1): sale la primera vez que se va a usar la IA. Quien va a
// enviar algo llama a `ensure()` antes; el servidor lo exige igualmente. La hoja vive en `App.vue`.
import { computed, nextTick, ref } from "vue";
import { defineStore } from "pinia";
import { aiNoticeStale } from "@/api/aiNotice";
import { api } from "@/api/client";
import { call } from "@/api/result";
import { navigation } from "@/api/space";
import type { components } from "@/api/schema";
import { useSessionStore } from "./session";

/**
 * Versión del texto de `AiNoticeText.vue`. Si el contrato publica otra, no compila: hay que
 * cambiar el texto a la vez. En el servidor está en `domain/accounts/ai_notice.py` y en
 * `api/schemas/auth.py`.
 */
export const AI_NOTICE_VERSION: components["schemas"]["AiNoticeOut"]["version"] = "2026-12-30";

export const useAiNoticeStore = defineStore("aiNotice", () => {
  const session = useSessionStore();
  const pending = computed(() => session.user?.ai_notice.pending === true);
  const asking = ref(false);
  const saving = ref(false);
  const failed = ref(false);
  let waiting: Array<(accepted: boolean) => void> = [];

  /** Verdadero si se puede usar la IA. Si falta aceptar el aviso, lo pregunta. */
  function ensure(): Promise<boolean> {
    if (!pending.value) return Promise.resolve(true);
    failed.value = false;
    asking.value = true;
    return new Promise((resolve) => waiting.push(resolve));
  }

  /** Cierra la hoja y, cuando ya ha devuelto el foco, contesta a quien esperaba. */
  async function answer(accepted: boolean) {
    asking.value = false;
    const resolvers = waiting;
    waiting = [];
    await nextTick();
    for (const resolve of resolvers) resolve(accepted);
  }

  async function accept() {
    if (saving.value) return;
    const userId = session.user?.user_id;
    saving.value = true;
    failed.value = false;
    const r = await call(() =>
      api.PUT("/api/auth/ai-notice", { body: { version: AI_NOTICE_VERSION } }),
    );
    saving.value = false;
    // Se cerró la sesión, o entró otra persona, mientras se guardaba.
    if (session.user?.user_id !== userId) return;
    if (r.ok && r.data.user_id !== userId) {
      // En otra pestaña ha entrado otra persona: nada de lo que hay aquí es suyo (S10-29).
      session.clear();
      navigation.reload("/");
    } else if (r.ok) {
      session.user = r.data;
      await answer(true);
    } else if (r.status === 401) session.clear();
    else if (aiNoticeStale.value) await answer(false);
    else failed.value = true;
  }

  const decline = () => answer(false);

  session.onClear(() => void answer(false));

  return { pending, asking, saving, failed, ensure, accept, decline };
});
