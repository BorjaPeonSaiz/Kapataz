<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import type { VoiceAlert } from "./useVoice";

// Aviso de la voz en la zona de avisos del chat (docs/09 §5 y §6). El texto sale del motivo,
// nunca de lo que escriba el servidor (CA-VO-20).
const props = defineProps<{ notice: VoiceAlert; canRetry: boolean }>();
defineEmits<{ retry: [] }>();

const { t } = useI18n();

const INFO: ReadonlySet<VoiceAlert["kind"]> = new Set([
  "notUnderstood",
  "inProgress",
  "tooMany",
  "busy",
  "gone",
  "tooShort",
]);
const tone = computed(() => (INFO.has(props.notice.kind) ? "info" : "warning"));

const title = computed(() => {
  const n = props.notice;
  if (n.kind === "permission") return t("chat.voice.permissionTitle");
  if (n.kind === "tooMany" || n.kind === "busy") {
    return t(`chat.voice.${n.kind}`, { seconds: n.seconds });
  }
  return t(`chat.voice.${n.kind}`);
});
</script>

<template>
  <BaseAlert :tone="tone" :title="title" data-testid="voice-notice">
    <template v-if="notice.kind === 'permission'" #default>{{
      t("chat.voice.permissionBody")
    }}</template>
    <template v-if="canRetry" #actions>
      <BaseButton write variant="secondary" @click="$emit('retry')">{{
        t("chat.retry")
      }}</BaseButton>
    </template>
  </BaseAlert>
</template>
