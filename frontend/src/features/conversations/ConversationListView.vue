<script setup lang="ts">
// Las conversaciones del chat (docs/11 §13.1, K21): volver a una y seguirla, o borrarla.
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRouter } from "vue-router";
import { problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import ListResults from "@/components/list/ListResults.vue";
import { useCursorList } from "@/components/list/useCursorList";
import { formatDateMedium, formatTime } from "@/lib/format";
import { tellDeleted } from "@/features/chat/storage";
import { useChatStore, type OpenResult } from "@/stores/chat";
import { deleteConversation, listConversations, type ConversationSummary } from "./api";

const { t } = useI18n();
const router = useRouter();
const chat = useChatStore();
const list = useCursorList<ConversationSummary, null, null>((_, cursor) =>
  listConversations(cursor),
);
const load = () => list.load(null);
onMounted(load);
// Si se va a otra pantalla mientras se abre una, ni se cambia el chat ni se le lleva a él.
const leaving = new AbortController();
onBeforeUnmount(() => leaving.abort());

const title = ref<HTMLElement | null>(null);
/** La que se está abriendo. */
const opening = ref<string | null>(null);
const notOpened = ref<Exclude<OpenResult, "opened"> | null>(null);
const target = ref<ConversationSummary | null>(null);
const deleting = ref(false);
const failure = ref("");
const done = ref("");

function clearNotices() {
  notOpened.value = null;
  failure.value = done.value = "";
}

async function open({ id }: ConversationSummary) {
  if (opening.value) return;
  clearNotices();
  opening.value = id;
  const result = await chat.open(id, leaving.signal);
  if (leaving.signal.aborted) return;
  opening.value = null;
  if (result === "opened") return router.push({ name: "chat" });
  notOpened.value = result;
  if (result === "gone") await load();
}

function askToRemove(conversation: ConversationSummary) {
  clearNotices();
  // Puede ser la que está respondiendo, y su respuesta volvería a guardarla.
  if (chat.sending) notOpened.value = "busy";
  else target.value = conversation;
}

async function remove() {
  const conversation = target.value;
  if (!conversation || deleting.value) return;
  clearNotices();
  deleting.value = true;
  const r = await deleteConversation(conversation.id);
  deleting.value = false;
  target.value = null;
  // Si ya no estaba, es lo que se quería.
  if (!r.ok && r.status !== 404) {
    failure.value = t(r.offline ? "errors.network" : problemMessageKey(r));
    return;
  }
  chat.forget(conversation.id);
  tellDeleted(conversation.id);
  await load();
  done.value = t("conversations.delete.done");
  // La fila ya no está.
  await nextTick();
  title.value?.focus();
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <RouterLink
      :to="{ name: 'chat' }"
      class="focus-ring -ml-3 inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
    >
      ‹ {{ t("conversations.back") }}
    </RouterLink>
    <header class="flex flex-col gap-1">
      <h1 ref="title" tabindex="-1" class="font-display text-2xl text-text outline-none">
        {{ t("conversations.title") }}
      </h1>
      <p class="text-sm text-muted">{{ t("conversations.intro") }}</p>
    </header>

    <p role="status" class="text-sm text-success empty:hidden">{{ done }}</p>
    <BaseAlert v-if="failure" tone="danger" :title="failure" />
    <BaseAlert
      v-if="notOpened"
      :tone="notOpened === 'failed' ? 'danger' : 'warning'"
      :title="t(`conversations.open.${notOpened}`)"
    />

    <ListResults
      :list="list"
      scope="conversations"
      :total="null"
      :offline-text="t('conversations.offline')"
      empty-kind="none"
      empty-filter-text=""
      query=""
      @retry="load"
    >
      <template #empty>
        <h2 class="font-display text-xl text-text">{{ t("conversations.empty.title") }}</h2>
        <p class="text-text">{{ t("conversations.empty.body") }}</p>
        <LinkButton :to="{ name: 'chat' }" size="lg">
          {{ t("conversations.empty.action") }}
        </LinkButton>
      </template>
      <template #default="{ item }">
        <div
          class="flex items-center gap-2 rounded-md border border-border-strong bg-surface p-2"
          data-testid="conversation"
        >
          <button
            type="button"
            class="focus-ring flex min-h-14 min-w-0 flex-1 flex-col justify-center rounded-md px-2 text-left hover-hover:hover:bg-surface-alt"
            :aria-busy="opening === item.id || undefined"
            @click="open(item)"
          >
            <span class="line-clamp-2 break-words font-semibold text-text">{{ item.title }}</span>
            <span class="num text-sm text-muted">
              {{ formatDateMedium(item.last_message_at) }}, {{ formatTime(item.last_message_at) }}
            </span>
          </button>
          <BaseButton
            write
            variant="ghost"
            :aria-label="t('conversations.delete.label', { title: item.title })"
            @click="askToRemove(item)"
          >
            {{ t("conversations.delete.action") }}
          </BaseButton>
        </div>
      </template>
    </ListResults>

    <ConfirmSheet
      v-if="target"
      write
      danger
      :title="t('conversations.delete.title')"
      :body="t('conversations.delete.body')"
      :confirm-label="t('conversations.delete.confirm')"
      :cancel-label="t('conversations.delete.cancel')"
      :loading="deleting"
      @confirm="remove"
      @cancel="target = null"
    />
  </main>
</template>
