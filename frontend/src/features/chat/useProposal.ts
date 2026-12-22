// Estado de una tarjeta de propuesta (docs/07 §8.2). Lo que dice el servidor vive en el store del
// chat (solo en memoria); aquí, lo que solo importa mientras se ve: la petición en curso, el
// último fallo y los relojes de la caducidad y de `Retry-After`.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { PROBLEM } from "@/api/problem";
import type { ApiFailure } from "@/api/result";
import { useChatStore } from "@/stores/chat";
import { useQuotesStore } from "@/stores/quotes";
import { contentOf, decideProposal, getProposal, toProposal, type ProposalVerb } from "./proposal";

export type ProposalState =
  "checking" | "unreachable" | "gone" | "pending" | "stale" | "expired" | "created" | "discarded";
export type ProposalFailure = "error" | "offline" | "subscription" | "space";

// Espera si el 429 no trae `Retry-After`: la ventana del servidor es de un minuto.
const DEFAULT_WAIT_SECONDS = 60;

export function useProposal(id: string) {
  const chat = useChatStore();
  const quotes = useQuotesStore();

  const action = computed(() => chat.proposals[id] ?? null);
  // Por qué no se puede usar, si no lo dice el estado del servidor.
  const unusable = ref<"unreachable" | "gone" | "stale" | null>(null);
  const timedOut = ref(false);
  const working = ref<ProposalVerb | null>(null);
  const failed = ref<{ verb: ProposalVerb; kind: ProposalFailure } | null>(null);
  const waitSeconds = ref<number | null>(null);

  const state = computed<ProposalState>(() => {
    const a = action.value;
    if (a?.status === "executed") return "created";
    if (a?.status === "discarded") return "discarded";
    if (a?.status === "expired") return "expired";
    if (unusable.value) return unusable.value;
    if (!a) return "checking";
    // Una carga que no se entiende: no hay nada que confirmar.
    if (!contentOf(a)) return "gone";
    // Una petición en curso la decide el servidor, aunque llegue la hora mientras tanto.
    return timedOut.value && !working.value ? "expired" : "pending";
  });

  let expiry: ReturnType<typeof setTimeout> | null = null;
  let wait: ReturnType<typeof setTimeout> | null = null;

  function armExpiry() {
    if (expiry) clearTimeout(expiry);
    expiry = null;
    timedOut.value = false;
    const a = action.value;
    if (a?.status !== "pending") return;
    const left = new Date(a.expires_at).getTime() - Date.now();
    if (left <= 0) timedOut.value = true;
    else {
      expiry = setTimeout(() => {
        timedOut.value = true;
      }, left);
    }
  }

  function holdFor(seconds: number) {
    if (wait) clearTimeout(wait);
    const whole = Math.ceil(seconds);
    waitSeconds.value = whole;
    wait = setTimeout(() => {
      waitSeconds.value = null;
    }, whole * 1000);
  }

  /** Pide el estado al servidor: al recargar la página o cuando una respuesta no lo aclara. */
  async function check() {
    unusable.value = null;
    const r = quotes.observe(await getProposal(id));
    const proposal = r.ok ? toProposal(r.data) : null;
    if (proposal) chat.setProposal(proposal);
    else unusable.value = !r.ok && r.status === 404 ? "gone" : "unreachable";
  }

  async function explain(verb: ProposalVerb, f: ApiFailure) {
    if (f.status === 404) unusable.value = "gone";
    else if (f.status === 429) holdFor(f.retryAfter ?? DEFAULT_WAIT_SECONDS);
    else if (f.type === PROBLEM.pendingActionStale) unusable.value = "stale";
    else if (f.type === PROBLEM.pendingActionExpired) timedOut.value = true;
    // Otra pestaña ha cambiado de espacio: no se ha escrito nada y la propuesta sigue valiendo.
    else if (f.type === PROBLEM.spaceChanged) failed.value = { verb, kind: "space" };
    else if (f.status === 409) {
      // Ya se resolvió en otro sitio, o no se puede usar: manda lo que diga el servidor.
      await check();
      if (!unusable.value && action.value?.status === "pending") unusable.value = "stale";
    } else if (f.type === PROBLEM.subscriptionInactive) {
      failed.value = { verb, kind: "subscription" };
    } else failed.value = { verb, kind: f.offline ? "offline" : "error" };
  }

  async function decide(verb: ProposalVerb) {
    if (working.value || waitSeconds.value !== null || state.value !== "pending") return;
    working.value = verb;
    failed.value = null;
    const r = quotes.observe(await decideProposal(id, verb));
    const proposal = r.ok ? toProposal(r.data) : null;
    if (proposal) chat.setProposal(proposal);
    else if (r.ok) failed.value = { verb, kind: "error" };
    else await explain(verb, r);
    working.value = null;
  }

  watch(() => [action.value?.status, action.value?.expires_at], armExpiry, { immediate: true });
  onMounted(() => {
    if (!action.value) void check();
  });
  onBeforeUnmount(() => {
    if (expiry) clearTimeout(expiry);
    if (wait) clearTimeout(wait);
  });

  return { action, state, working, failed, waitSeconds, check, decide };
}
