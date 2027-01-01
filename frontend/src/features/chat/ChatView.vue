<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ChatBubble from "@/components/base/ChatBubble.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import OverdueNotice from "@/features/invoices/OverdueNotice.vue";
import { formatDateLong, writtenDay } from "@/lib/format";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useChatStore } from "@/stores/chat";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import ChatCalculation from "./ChatCalculation.vue";
import ChatComposer from "./ChatComposer.vue";
import type { NoticeKind } from "./ChatNotice.vue";
import ChatNoticeZone from "./ChatNoticeZone.vue";
import ChatSources from "./ChatSources.vue";
import ProposalCard from "./ProposalCard.vue";
import { toolActivityKey } from "./tools";
import { useChatScroll } from "./useChatScroll";
import { useUnsavedWork } from "@/lib/unsavedWork";
import { useShortViewport } from "@/lib/useShortViewport";
import { appendDictation, canRecord, useVoice } from "./voice/useVoice";

const { t } = useI18n();
const chat = useChatStore();
const session = useSessionStore();
const account = useQuotesStore();
const aiNotice = useAiNoticeStore();

const draft = ref("");
const scroller = ref<HTMLElement | null>(null);
const composer = ref<InstanceType<typeof ChatComposer> | null>(null);
const noticeZone = ref<InstanceType<typeof ChatNoticeZone> | null>(null);
// Texto de la región `status` (única): progreso del turno y «conversación recuperada».
const statusText = ref("");

const { atBottom, attach, follow, toEnd } = useChatScroll(scroller);
const shortViewport = useShortViewport();

// Aviso sobre el campo, de uno en uno. Prioridad: suscripción, límite, fallo, conversación
// caducada y, al final, el aviso de uso. Con el teclado abierto, el de uso se oculta.
const notice = computed<{ kind: NoticeKind } | null>(() => {
  switch (chat.problem) {
    case "subscription":
      return { kind: "subscription" };
    case "limit":
      return { kind: "limit" };
    case "unavailable":
    case "offline":
      return { kind: chat.problem };
    case "other":
      return { kind: "failure" };
    case "gone":
      return { kind: "gone" };
    case "busy":
      return { kind: "busy" };
    default:
      return chat.usageNotice && !shortViewport.value ? { kind: "usage" } : null;
  }
});

// Voz (docs/09-diseno-voz.md): sin chat o sin un navegador que grabe, no hay botón (D7).
const recordable = canRecord();
const voice = reactive(
  useVoice({
    onText: (text) => {
      draft.value = appendDictation(draft.value, text);
      void focusInputAtEnd();
    },
    announce: (text) => void announce(text),
    onBlocked: (kind, periodEnd) => chat.blockAssistant(kind, periodEnd),
    focusButton: () => void focusMicOrNotice(),
  }),
);
// Un dictado que no se pudo subir solo está aquí, aunque la voz ya haya acabado.
useUnsavedWork(() => !!draft.value.trim() || voice.phase !== "idle" || voice.canRetry);
const showMic = computed(() => recordable && !chat.blocked);
// Prioridad de los avisos (docs/09 §4): los del chat, luego el de la voz y al final el de uso.
const chatNotice = computed(() =>
  notice.value && (notice.value.kind !== "usage" || !voice.notice) ? notice.value : null,
);
const voiceNotice = computed(() => (chatNotice.value ? null : voice.notice));

// «Volver a intentarlo» vive en el aviso cuando lo hay; si no, junto al mensaje.
const retryInNotice = computed(() =>
  ["unavailable", "offline", "failure"].includes(notice.value?.kind ?? ""),
);
// Sin suscripción no se importan documentos (RN-12), se sepa por el chat o por otra pantalla.
const showAttach = computed(() => chat.problem !== "subscription" && !account.readOnly);
const canRetry = computed(() => !chat.sending && !chat.blocked);

const limitDate = computed(() => formatDateLong(writtenDay(chat.limitEnd)));
const placeholder = computed(() => {
  if (chat.problem === "limit" && limitDate.value) {
    return t("chat.limit.hint", { date: limitDate.value });
  }
  return chat.blocked ? t("chat.unavailableHint") : t("chat.placeholder");
});

const activity = computed(() =>
  chat.activeTool ? t(toolActivityKey(chat.activeTool)) : undefined,
);

function focusInput() {
  composer.value?.focusInput();
}

async function focusInputAtEnd() {
  await nextTick();
  composer.value?.focusInputAtEnd();
}

// Una frase igual a la anterior no cambia la región y el lector no la repite (grabar dos veces
// seguidas): se vacía antes (CA-VO-04).
async function announce(text: string) {
  statusText.value = "";
  await nextTick();
  statusText.value = text;
}

// Si el botón ya no está (el servidor dijo que no hay chat), el foco va a la zona de avisos.
async function focusMicOrNotice() {
  await nextTick();
  if (!composer.value?.focusMic()) noticeZone.value?.focus();
}

async function submit() {
  const text = draft.value;
  if (!text.trim() || chat.sending || chat.blocked) return;
  // Sin aceptar el aviso no se envía nada, y lo escrito se queda en el campo.
  if (!(await aiNotice.ensure())) return;
  voice.dismissNotice();
  draft.value = "";
  focusInput();
  void toEnd();
  await chat.send(text);
}

async function pressMic() {
  // Se pregunta antes de grabar, no con el audio ya hecho.
  if (voice.phase === "idle" && !(await aiNotice.ensure())) return;
  voice.press();
}

async function retry() {
  if (!(await aiNotice.ensure())) return;
  focusInput();
  void toEnd();
  await chat.retry();
}

// «Parar» sale donde estaba «Enviar»: el segundo toque de un doble clic no puede cortar lo que se
// acaba de enviar.
const DOUBLE_CLICK_MS = 500;
let sentAt = -Infinity;
function stop() {
  if (performance.now() - sentAt >= DOUBLE_CLICK_MS) chat.stop();
}

function startNew() {
  chat.startNew();
  focusInput();
}

function closeUsage() {
  chat.dismissUsageNotice();
  focusInput();
}

// El DELETE de la voz va antes que el logout, o saldría sin sesión y el audio se quedaría en cola.
onBeforeUnmount(session.onBeforeLogout(() => voice.dispose()));

// Progreso para el lector de pantalla: una frase por turno, nunca token a token.
watch(
  () => chat.sending,
  (sending) => {
    const proposalId = chat.messages[chat.messages.length - 1]?.proposalId;
    const proposed = !!proposalId && chat.proposals[proposalId]?.status === "pending";
    if (sending) sentAt = performance.now();
    if (sending) statusText.value = t("chat.responding");
    else statusText.value = proposed ? t("chat.proposal.pending") : "";
    if (!sending) {
      // Al terminar el turno el foco sigue en el campo (si no se ha ido a otro sitio).
      void nextTick(() => {
        const active = document.activeElement;
        if (!active || active === document.body) focusInput();
      });
    }
  },
);
watch(
  () => chat.firstTool,
  (tool) => {
    if (tool && chat.sending) statusText.value = t(toolActivityKey(tool));
  },
);
watch(
  () => chat.slow,
  (slow) => {
    if (slow) statusText.value = t("chat.progress.slow");
  },
);
watch(
  () => chat.newState,
  (state) => {
    if (state === "restored") statusText.value = t("chat.new.restored");
  },
);

// El texto que no llegó a enviarse (límite, conversación caducada) vuelve al campo.
async function restoreDraft(text: string | null) {
  if (text === null) return;
  if (!draft.value) draft.value = text;
  chat.draftToRestore = null;
  await nextTick();
  focusInput();
}
watch(() => chat.draftToRestore, restoreDraft);
// Lo que está a medio escribir espera a la vuelta, por ejemplo tras «Adjuntar».
onBeforeUnmount(() => {
  if (draft.value.trim() && session.user) chat.draftToRestore = draft.value;
});

// Escribir retira el aviso de la voz (docs/09 §4).
watch(draft, () => {
  if (voice.notice && !voice.active) voice.dismissNotice();
});
// Sin chat, nada de dictar a medias. El botón y la franja desaparecen: si el foco estaba en
// ellos, va a la zona de avisos (CA-VO-23).
watch(
  () => chat.blocked,
  (blocked) => {
    if (!blocked) return;
    const lostFocus = voice.phase !== "idle" && !!composer.value?.hasFocus();
    void voice.dispose();
    if (lostFocus) void focusMicOrNotice();
  },
);

// Sigue lo último que llega solo si el usuario estaba abajo.
watch(
  () => [chat.messages.length, chat.pending, chat.activeTool, chat.slow],
  () => void follow(),
);

onMounted(() => {
  chat.restore();
  void restoreDraft(chat.draftToRestore);
  attach();
  void toEnd();
});
</script>

<template>
  <div
    class="mx-auto flex h-[calc(100dvh-var(--app-header-h)-var(--demo-band-h,0px)-var(--app-notices-h,0px))] w-full max-w-chat flex-col"
  >
    <header class="flex flex-wrap items-center justify-between gap-x-2 px-4 py-2 sm:px-6">
      <h1 class="text-xl">{{ t("chat.title") }}</h1>
      <div class="flex items-center max-sm:-mr-3">
        <LinkButton :to="{ name: 'conversations' }" variant="ghost" class="max-sm:px-3">
          {{ t("conversations.title") }}
        </LinkButton>
        <template v-if="chat.messages.length > 0">
          <BaseButton
            variant="ghost"
            class="max-sm:px-3"
            :disabled="chat.sending"
            :aria-describedby="chat.sending ? 'chat-new-busy' : undefined"
            @click="startNew"
          >
            <span aria-hidden="true" class="sm:hidden">+ {{ t("chat.new.short") }}</span>
            <span class="sr-only sm:not-sr-only">{{ t("chat.new.label") }}</span>
          </BaseButton>
          <span v-if="chat.sending" id="chat-new-busy" class="sr-only">{{
            t("chat.new.busy")
          }}</span>
        </template>
      </div>
    </header>

    <div v-if="chat.newState === 'fresh'" class="px-4 pb-2 sm:px-6">
      <BaseAlert tone="info" :title="t('chat.new.done')">
        <template #actions>
          <BaseButton variant="secondary" @click="chat.undoNew()">{{
            t("chat.new.undo")
          }}</BaseButton>
        </template>
      </BaseAlert>
    </div>

    <div class="relative flex min-h-0 flex-1 flex-col">
      <!-- `relative`: sin él, los `sr-only` de dentro alargan la página y dejan un hueco debajo. -->
      <main id="contenido" ref="scroller" class="relative flex-1 overflow-y-auto px-4 pb-4 sm:px-6">
        <template v-if="chat.messages.length === 0 && chat.pending === null">
          <!-- Vencidas, en una línea, donde se abre la app (CA-FA-11). -->
          <OverdueNotice compact class="mt-4" />
          <div class="flex flex-col items-center gap-2 py-8 text-center">
            <p class="text-muted">{{ t("chat.empty") }}</p>
            <DemoTryButton />
          </div>
        </template>
        <p v-if="chat.truncated" class="pb-3 text-center text-sm text-muted">
          {{ t("chat.truncated") }}
        </p>
        <!-- Región viva: solo se añaden mensajes completos, así que el lector de pantalla
             los lee una vez y no token a token (el texto en curso va fuera, aria-hidden). -->
        <!-- role="log" va fuera de la lista: en el <ol> le quitaría su papel de lista a los <li>. -->
        <div
          role="log"
          :aria-label="t('chat.log')"
          aria-live="polite"
          aria-relevant="additions"
          :aria-busy="chat.sending"
        >
          <ol class="flex list-none flex-col gap-3 p-0">
            <li v-for="m in chat.messages" :key="m.id" class="flex flex-col gap-1">
              <!-- Una propuesta sin texto del asistente no deja una burbuja vacía. -->
              <ChatBubble
                v-if="m.text || m.stopped || !m.proposalId"
                :role="m.role"
                :failed="m.failed"
              >
                <span class="sr-only"
                  >{{ m.role === "user" ? t("chat.you") : t("chat.assistant") }}:
                </span>
                {{ m.text }}
                <span v-if="m.failed" class="mt-2 block text-sm text-danger">{{
                  t("chat.errorBubble")
                }}</span>
                <span
                  v-if="m.stopped"
                  class="text-sm text-muted"
                  :class="{ 'mt-2 block': m.text }"
                  >{{ t("chat.stopped") }}</span
                >
                <BaseButton
                  v-if="m.failed && canRetry && !retryInNotice"
                  write
                  variant="secondary"
                  class="mt-2"
                  @click="retry"
                >
                  {{ t("chat.retry") }}
                </BaseButton>
                <template
                  v-if="m.role === 'assistant' && !m.failed && (m.sources?.length || m.hadDetail)"
                  #footer
                >
                  <ChatSources
                    v-if="m.sources?.length"
                    :sources="m.sources"
                    :truncated="m.sourcesTruncated"
                  />
                  <ChatCalculation v-if="m.steps?.length" :steps="m.steps" />
                  <p v-else-if="m.hadDetail" class="text-sm text-muted">
                    {{ t(m.reopened ? "chat.calc.reopened" : "chat.calc.gone") }}
                  </p>
                </template>
              </ChatBubble>
              <ProposalCard
                v-if="m.proposalId"
                :key="m.proposalId"
                :proposal-id="m.proposalId"
                class="mt-1"
                @announce="statusText = $event"
              />
              <div
                v-if="chat.unansweredId === m.id"
                class="flex flex-wrap items-center justify-end gap-2 text-sm text-muted"
              >
                <span>{{ t("chat.unanswered") }}</span>
                <BaseButton
                  v-if="canRetry && !retryInNotice"
                  write
                  variant="secondary"
                  @click="retry"
                >
                  {{ t("chat.retry") }}
                </BaseButton>
              </div>
            </li>
          </ol>
        </div>
        <div v-if="chat.pending !== null" class="mt-3 flex flex-col gap-1" aria-hidden="true">
          <ChatBubble
            role="assistant"
            :typing="chat.pending === '' && !activity"
            :activity="chat.pending === '' ? activity : undefined"
            >{{ chat.pending }}</ChatBubble
          >
          <p v-if="chat.slow" class="px-1 text-sm text-muted">{{ t("chat.progress.slow") }}</p>
        </div>
      </main>
      <div
        v-if="!atBottom && chat.messages.length > 0"
        class="absolute bottom-3 right-4 sm:right-6"
      >
        <BaseButton
          variant="secondary"
          class="bg-surface shadow-2"
          :aria-label="t('chat.scrollEndLabel')"
          @click="toEnd"
        >
          {{ t("chat.scrollEnd") }}
        </BaseButton>
      </div>
    </div>

    <!-- Única región de estado del progreso: una frase por turno. -->
    <p role="status" aria-atomic="true" class="sr-only">{{ statusText }}</p>

    <ChatNoticeZone
      ref="noticeZone"
      :notice="chatNotice?.kind ?? null"
      :voice-notice="voiceNotice"
      :can-retry-voice="voice.canRetry"
      @retry="retry"
      @retry-voice="voice.retry()"
      @close="closeUsage"
    />
    <ChatComposer
      ref="composer"
      v-model="draft"
      :voice="voice"
      :show-mic="showMic"
      :show-attach="showAttach"
      :placeholder="placeholder"
      :sending="chat.sending"
      :stopping="chat.stopping"
      :blocked="chat.blocked"
      @submit="submit"
      @stop="stop"
      @press-mic="pressMic"
      @cancel-voice="voice.cancel()"
    />
  </div>
</template>
