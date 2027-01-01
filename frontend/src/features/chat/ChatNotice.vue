<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDateLong, writtenDay } from "@/lib/format";
import SupportText from "@/components/base/SupportText.vue";

// Un solo aviso a la vez sobre el campo (docs/06-diseno-chat.md §5). El texto se elige por el
// tipo de aviso, no por lo que escribe el servidor; `detail` solo cubre un código desconocido.
export type NoticeKind =
  "subscription" | "limit" | "unavailable" | "offline" | "failure" | "gone" | "usage" | "busy";

const props = defineProps<{
  kind: NoticeKind;
  /** Renovación del periodo (ISO), para el límite y el aviso de uso. */
  periodEnd?: string | null;
  percent?: number;
  /** Segundos de `Retry-After` del 429 (aviso `busy`). */
  retryAfter?: number | null;
  detail?: string;
}>();

defineEmits<{ retry: []; close: [] }>();

const { t } = useI18n();
const date = computed(() => formatDateLong(writtenDay(props.periodEnd)));

// «En unos segundos» si no hay cifra o es corta; si no, «en N s». Sin cuentas atrás.
const SHORT_WAIT_S = 5;
const when = computed(() =>
  props.retryAfter && props.retryAfter > SHORT_WAIT_S
    ? t("chat.busy.inSeconds", { seconds: props.retryAfter })
    : t("chat.busy.soon"),
);

const tone = computed(() => {
  if (props.kind === "failure") return "danger" as const;
  if (props.kind === "gone" || props.kind === "usage") return "info" as const;
  return "warning" as const;
});

const title = computed(() => {
  switch (props.kind) {
    case "gone":
      return t("chat.gone");
    case "usage":
      return t("chat.usage.title", { percent: props.percent ?? 0 });
    default:
      return t(`chat.${props.kind}.title`);
  }
});

const body = computed(() => {
  switch (props.kind) {
    case "gone":
      return "";
    case "limit":
      return date.value ? t("chat.limit.body", { date: date.value }) : t("chat.limit.bodyNoDate");
    case "usage":
      return date.value ? t("chat.usage.body", { date: date.value }) : t("chat.usage.bodyNoDate");
    case "busy":
      return t("chat.busy.body", { when: when.value });
    case "failure":
      return props.detail || t("chat.failure.body");
    default:
      return t(`chat.${props.kind}.body`);
  }
});

const retryable = computed(() => ["unavailable", "offline", "failure"].includes(props.kind));
</script>

<template>
  <BaseAlert
    id="chat-notice"
    :tone="tone"
    :title="title"
    :dismissible="kind === 'usage'"
    :dismiss-label="t('chat.usage.dismiss')"
    @close="$emit('close')"
  >
    <template v-if="body" #default><SupportText :text="body" /></template>
    <template v-if="retryable || kind === 'limit'" #actions>
      <BaseButton v-if="retryable" write variant="secondary" @click="$emit('retry')">
        {{ t("chat.retry") }}
      </BaseButton>
      <RouterLink
        v-else
        to="/documentos"
        class="focus-ring inline-flex min-h-11 items-center justify-center rounded-full border-2 border-border-strong px-6 font-sans text-base font-semibold text-text no-underline hover-hover:hover:bg-surface-alt"
      >
        {{ t("chat.limit.documents") }}
      </RouterLink>
    </template>
  </BaseAlert>
</template>
