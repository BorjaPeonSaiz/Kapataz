<script setup lang="ts">
// Formulario del chat: adjuntar, dictar, escribir y enviar. En pantallas estrechas los dos botones
// van en su propia fila, para que quede sitio donde escribir.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import AttachButton from "./AttachButton.vue";
import type { VoicePhase } from "./voice/useVoice";
import VoiceButton from "./voice/VoiceButton.vue";
import VoiceStrip from "./voice/VoiceStrip.vue";

defineProps<{
  /** Lo que se enseña de la voz; quien la lleva es `useVoice`, en la pantalla del chat. */
  voice: {
    phase: VoicePhase;
    active: boolean;
    elapsed: number;
    remaining: number | null;
    slow: boolean;
  };
  showMic: boolean;
  /** Sin suscripción no se importan documentos (RN-12). */
  showAttach: boolean;
  placeholder: string;
  sending: boolean;
  /** Se ha pulsado «Parar» y aún no se ha cortado. */
  stopping: boolean;
  blocked: boolean;
}>();
const draft = defineModel<string>({ required: true });
const emit = defineEmits<{ submit: []; stop: []; pressMic: []; cancelVoice: [] }>();

const { t } = useI18n();
const form = ref<HTMLFormElement | null>(null);
const mic = ref<InstanceType<typeof VoiceButton> | null>(null);
const input = () => form.value?.querySelector<HTMLInputElement>("input:not([type=file])");

defineExpose({
  focusInput: () => input()?.focus(),
  focusInputAtEnd: () => {
    const el = input();
    el?.focus();
    el?.setSelectionRange(el.value.length, el.value.length);
  },
  /** Falso si no hay micrófono al que ir. */
  focusMic: () => {
    mic.value?.focus();
    return mic.value !== null;
  },
  hasFocus: () => !!form.value?.contains(document.activeElement),
});
</script>

<template>
  <div
    class="flex flex-col gap-1 border-t border-border bg-surface px-4 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-3 sm:px-6"
  >
    <form
      ref="form"
      class="flex items-end gap-2 max-[480px]:flex-wrap"
      @submit.prevent="emit('submit')"
      @keydown.esc="emit('cancelVoice')"
    >
      <div v-if="showAttach || showMic" class="flex items-center gap-2 max-[480px]:basis-full">
        <AttachButton v-if="showAttach" :disabled="voice.phase !== 'idle'" />
        <VoiceButton v-if="showMic" ref="mic" :phase="voice.phase" @press="emit('pressMic')" />
      </div>
      <!-- Mientras se dicta, la franja ocupa el sitio del campo; el borrador no se pierde. -->
      <VoiceStrip
        v-if="voice.active"
        :phase="voice.phase"
        :elapsed="voice.elapsed"
        :remaining="voice.remaining"
        :slow="voice.slow"
        @cancel="emit('cancelVoice')"
      />
      <template v-else>
        <div class="min-w-0 flex-1">
          <BaseField
            v-model="draft"
            :label="t('chat.input')"
            :placeholder="placeholder"
            autocomplete="off"
            :disabled="blocked"
            :describedby="blocked ? 'chat-notice' : undefined"
          />
        </div>
        <!-- Parar no escribe nada: también vale si se ha ido la conexión. -->
        <BaseButton
          v-if="sending"
          key="stop"
          variant="secondary"
          size="lg"
          :loading="stopping"
          :aria-label="t('chat.stopLabel')"
          @click="emit('stop')"
        >
          {{ t("chat.stop") }}
        </BaseButton>
        <BaseButton v-else key="send" write type="submit" size="lg" :disabled="blocked">
          {{ t("chat.send") }}
        </BaseButton>
      </template>
    </form>
    <p class="text-center text-sm text-muted">{{ t("chat.aiLine") }}</p>
  </div>
</template>
