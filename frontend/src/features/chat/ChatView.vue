<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ChatBubble from "@/components/base/ChatBubble.vue";
import OverdueNotice from "@/features/invoices/OverdueNotice.vue";
import { formatDateLong } from "@/lib/format";
import { useChatStore } from "@/stores/chat";
import { useSessionStore } from "@/stores/session";
import ChatCalculation from "./ChatCalculation.vue";
import ChatNotice, { type NoticeKind } from "./ChatNotice.vue";
import ChatSources from "./ChatSources.vue";
import ProposalCard from "./ProposalCard.vue";
import { toolActivityKey } from "./tools";
import { useChatScroll } from "./useChatScroll";
import { useShortViewport } from "@/lib/useShortViewport";

const { t } = useI18n();
const router = useRouter();
const chat = useChatStore();
const session = useSessionStore();

const draft = ref("");
const scroller = ref<HTMLElement | null>(null);
const form = ref<HTMLFormElement | null>(null);
const loggingOut = ref(false);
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
// «Volver a intentarlo» vive en el aviso cuando lo hay; si no, junto al mensaje.
const retryInNotice = computed(() =>
  ["unavailable", "offline", "failure"].includes(notice.value?.kind ?? ""),
);
const canRetry = computed(() => !chat.sending && !chat.blocked);

const limitDate = computed(() => formatDateLong(chat.limitEnd));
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
  form.value?.querySelector("input")?.focus();
}

async function submit() {
  const text = draft.value;
  if (!text.trim() || chat.sending || chat.blocked) return;
  draft.value = "";
  focusInput();
  void toEnd();
  await chat.send(text);
}

async function retry() {
  focusInput();
  void toEnd();
  await chat.retry();
}

function startNew() {
  chat.startNew();
  focusInput();
}

function closeUsage() {
  chat.dismissUsageNotice();
  focusInput();
}

async function logout() {
  loggingOut.value = true;
  try {
    await session.logout();
  } finally {
    chat.reset();
    loggingOut.value = false;
    await router.replace({ name: "login" });
  }
}

// Progreso para el lector de pantalla: una frase por turno, nunca token a token.
watch(
  () => chat.sending,
  (sending) => {
    const proposalId = chat.messages[chat.messages.length - 1]?.proposalId;
    const proposed = !!proposalId && chat.proposals[proposalId]?.status === "pending";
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
watch(
  () => chat.draftToRestore,
  async (text) => {
    if (text === null) return;
    if (!draft.value) draft.value = text;
    chat.draftToRestore = null;
    await nextTick();
    focusInput();
  },
);

// Sigue lo último que llega solo si el usuario estaba abajo.
watch(
  () => [chat.messages.length, chat.pending, chat.activeTool, chat.slow],
  () => void follow(),
);

onMounted(() => {
  chat.restore();
  attach();
  void toEnd();
});
</script>

<template>
  <div
    class="mx-auto flex h-[calc(100dvh-var(--app-header-h)-var(--demo-band-h,0px))] w-full max-w-chat flex-col"
  >
    <header class="flex items-center justify-between gap-2 px-4 py-2 sm:px-6">
      <h1 class="text-xl">{{ t("chat.title") }}</h1>
      <div class="flex items-center gap-2">
        <template v-if="chat.messages.length > 0">
          <BaseButton
            variant="ghost"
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
        <BaseButton variant="ghost" :loading="loggingOut" @click="logout">
          {{ loggingOut ? t("chat.logoutWorking") : t("chat.logout") }}
        </BaseButton>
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
      <main id="contenido" ref="scroller" class="flex-1 overflow-y-auto px-4 pb-4 sm:px-6">
        <template v-if="chat.messages.length === 0 && chat.pending === null">
          <!-- Vencidas, en una línea, donde se abre la app (CA-FA-11). -->
          <OverdueNotice compact class="mt-4" />
          <p class="py-8 text-center text-muted">{{ t("chat.empty") }}</p>
        </template>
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
              <ChatBubble v-if="m.text || !m.proposalId" :role="m.role" :failed="m.failed">
                <span class="sr-only"
                  >{{ m.role === "user" ? t("chat.you") : t("chat.assistant") }}:
                </span>
                {{ m.text }}
                <span v-if="m.failed" class="mt-2 block text-sm text-danger">{{
                  t("chat.errorBubble")
                }}</span>
                <BaseButton
                  v-if="m.failed && canRetry && !retryInNotice"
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
                    {{ t("chat.calc.gone") }}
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
                <BaseButton v-if="canRetry && !retryInNotice" variant="secondary" @click="retry">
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

    <div v-if="notice" class="px-4 pb-2 sm:px-6">
      <ChatNotice
        :kind="notice.kind"
        :period-end="chat.problem === 'limit' ? chat.limitEnd : chat.usage?.period_end"
        :percent="chat.usage?.percent_used"
        :retry-after="chat.retryAfter"
        :detail="chat.problemDetail"
        @retry="retry"
        @close="closeUsage"
      />
    </div>

    <form
      ref="form"
      class="flex items-end gap-2 border-t border-border bg-surface px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-6"
      @submit.prevent="submit"
    >
      <div class="min-w-0 flex-1">
        <BaseField
          v-model="draft"
          :label="t('chat.input')"
          :placeholder="placeholder"
          autocomplete="off"
          :disabled="chat.blocked"
          :describedby="chat.blocked ? 'chat-notice' : undefined"
        />
      </div>
      <BaseButton type="submit" size="lg" :loading="chat.sending" :disabled="chat.blocked">
        {{ chat.sending ? t("chat.sending") : t("chat.send") }}
      </BaseButton>
    </form>
  </div>
</template>
