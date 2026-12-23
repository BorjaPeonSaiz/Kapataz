<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import type { VoicePhase } from "./useVoice";

// Franja que ocupa el sitio del campo y de «Enviar» mientras se dicta (docs/09 §3 y §4). El
// tiempo no se anuncia: los anuncios van por la región de estado del chat (CA-VO-24).
const props = defineProps<{
  phase: VoicePhase;
  elapsed: number;
  /** Segundos que quedan en los 10 últimos; `null` antes. */
  remaining: number | null;
  slow: boolean;
}>();
defineEmits<{ cancel: [] }>();

const { t } = useI18n();

const clock = computed(() => {
  const s = Math.max(0, props.elapsed);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
});

const message = computed(() => {
  switch (props.phase) {
    case "queued":
      return t("chat.voice.queued");
    case "running":
      return t("chat.voice.transcribing");
    default:
      return t("chat.voice.uploading");
  }
});
</script>

<template>
  <div
    class="flex min-h-14 min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-md bg-surface-alt px-4 py-2 text-text"
    data-testid="voice-strip"
  >
    <p v-if="phase === 'recording'" class="flex min-w-0 flex-wrap items-center gap-2">
      <span class="h-3 w-3 shrink-0 rounded-full bg-danger" aria-hidden="true" />
      <span v-if="remaining === null">
        {{ t("chat.voice.recording") }}
        <span class="tabular-nums" aria-hidden="true" data-testid="voice-clock">{{ clock }}</span>
      </span>
      <span v-else class="tabular-nums" aria-hidden="true" data-testid="voice-clock">{{
        t("chat.voice.remaining", { seconds: remaining })
      }}</span>
    </p>
    <p v-else class="min-w-0">
      {{ message }}
      <span v-if="slow" class="block text-sm text-muted">{{ t("chat.voice.slow") }}</span>
    </p>
    <BaseButton variant="ghost" @click="$emit('cancel')">{{ t("chat.voice.cancel") }}</BaseButton>
  </div>
</template>
