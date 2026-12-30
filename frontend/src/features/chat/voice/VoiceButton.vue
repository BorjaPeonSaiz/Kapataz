<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { online } from "@/lib/online";
import type { VoicePhase } from "./useVoice";

// Botón del micrófono, a la izquierda del campo (docs/09-diseno-voz.md §3, §4 y §8). Siempre es
// el mismo elemento: al cambiar de estado no se pierde el foco (CA-VO-23).
const props = defineProps<{ phase: VoicePhase }>();
const emit = defineEmits<{ press: [] }>();

const { t } = useI18n();
const button = ref<HTMLButtonElement | null>(null);

const recording = computed(() => props.phase === "recording");
const busy = computed(() => !recording.value && props.phase !== "idle");
// Pidiendo permiso, el micrófono sigue igual, solo con `aria-busy` (docs/09 §3): la rueda y
// «Transcribiendo», solo cuando ya hay audio.
// Lo dictado se transcribe en el servidor: sin conexión no se empieza a grabar (RF-MO-03).
const offline = computed(() => props.phase === "idle" && !online.value);
const working = computed(() => busy.value && props.phase !== "permission");
const label = computed(() => {
  if (recording.value) return t("chat.voice.stop");
  if (working.value) return t("chat.voice.busyLabel");
  return t("chat.voice.dictate");
});

function onClick() {
  // aria-disabled no bloquea el clic: ocupado o sin conexión, no hace nada.
  if (!busy.value && !offline.value) emit("press");
}

defineExpose({ focus: () => button.value?.focus() });
</script>

<template>
  <button
    ref="button"
    type="button"
    :aria-label="label"
    :aria-busy="busy || undefined"
    :aria-disabled="busy || offline || undefined"
    :aria-describedby="offline ? 'offline-notice' : undefined"
    data-testid="voice-button"
    class="focus-ring relative inline-flex h-14 w-14 shrink-0 items-center justify-center rounded-full border-2"
    :class="[
      recording
        ? 'border-transparent bg-danger text-on-danger'
        : 'border-border-strong bg-transparent text-text hover-hover:hover:bg-surface-alt',
      offline ? 'cursor-not-allowed opacity-60' : '',
    ]"
    @click="onClick"
  >
    <!-- Anillo que late al grabar; con movimiento reducido, fijo. -->
    <span
      v-if="recording"
      class="absolute -inset-1 animate-pulse rounded-full border-4 border-danger motion-reduce:animate-none"
      aria-hidden="true"
      data-testid="voice-ring"
    />
    <!-- Grabando: cuadrado de parar; el estado no depende del color (CA-VO-27). -->
    <svg
      v-if="recording"
      class="h-6 w-6"
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      data-testid="voice-stop-icon"
    >
      <rect x="6" y="6" width="12" height="12" rx="2" />
    </svg>
    <template v-else-if="working">
      <svg
        class="h-6 w-6 animate-spin motion-reduce:hidden"
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="3" opacity="0.25" />
        <path
          d="M21 12a9 9 0 0 0-9-9"
          stroke="currentColor"
          stroke-width="3"
          stroke-linecap="round"
        />
      </svg>
      <!-- Reloj de arena fijo con movimiento reducido. -->
      <svg
        class="hidden h-6 w-6 motion-reduce:block"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M6 3h12M6 21h12M7 3c0 5 10 5 10 9s-10 4-10 9M17 3c0 5-10 5-10 9s10 4 10 9" />
      </svg>
    </template>
    <svg
      v-else
      class="h-6 w-6"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      data-testid="voice-mic-icon"
    >
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  </button>
</template>
