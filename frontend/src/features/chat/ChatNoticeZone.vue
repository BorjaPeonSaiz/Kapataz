<script setup lang="ts">
// Zona de avisos del chat, encima del formulario, de uno en uno (docs/09 §4). Recibe el foco
// cuando el micrófono desaparece porque ya no hay chat (CA-VO-23).
import { ref } from "vue";
import { useChatStore } from "@/stores/chat";
import ChatNotice, { type NoticeKind } from "./ChatNotice.vue";
import VoiceNotice from "./voice/VoiceNotice.vue";
import type { VoiceAlert } from "./voice/useVoice";

defineProps<{
  notice: NoticeKind | null;
  voiceNotice: VoiceAlert | null;
  canRetryVoice: boolean;
}>();
const emit = defineEmits<{ retry: []; retryVoice: []; close: [] }>();

const chat = useChatStore();
const zone = ref<HTMLElement | null>(null);
defineExpose({ focus: () => zone.value?.focus() });
</script>

<template>
  <div
    v-if="notice || voiceNotice"
    ref="zone"
    tabindex="-1"
    class="px-4 pb-2 focus:outline-none sm:px-6"
  >
    <VoiceNotice
      v-if="voiceNotice"
      :notice="voiceNotice"
      :can-retry="canRetryVoice"
      @retry="emit('retryVoice')"
    />
    <ChatNotice
      v-else-if="notice"
      :kind="notice"
      :period-end="chat.problem === 'limit' ? chat.limitEnd : chat.usage?.period_end"
      :percent="chat.usage?.percent_used"
      :retry-after="chat.retryAfter"
      :detail="chat.problemDetail"
      @retry="emit('retry')"
      @close="emit('close')"
    />
  </div>
</template>
