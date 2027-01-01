<script setup lang="ts">
import { computed } from "vue";
import SupportText from "@/components/base/SupportText.vue";

type Tone = "info" | "success" | "warning" | "danger";

const props = defineProps<{
  tone?: Tone;
  /** Frase corta que dice qué ha pasado. */
  title: string;
  /** Mensaje persistente que no debe interrumpir (p. ej. la marca de demostración). */
  quiet?: boolean;
  /** Muestra un botón para cerrar el aviso (emite `close`). */
  dismissible?: boolean;
  /** Nombre accesible del botón de cerrar; obligatorio si `dismissible`. */
  dismissLabel?: string;
}>();

defineEmits<{ close: [] }>();

const tone = computed<Tone>(() => props.tone ?? "info");

// El error interrumpe (alert); el resto se anuncia con calma (status).
const role = computed(() => (tone.value === "danger" && !props.quiet ? "alert" : "status"));

const toneClasses: Record<Tone, string> = {
  info: "bg-info-bg text-text border-primary",
  success: "bg-success-bg text-text border-success",
  warning: "bg-warning-bg text-text border-warning",
  danger: "bg-danger-bg text-text border-danger",
};
const iconClasses: Record<Tone, string> = {
  info: "text-primary",
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
};
const icons: Record<Tone, string> = {
  info: "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v1a1 1 0 1 1-2 0V7Zm0 4a1 1 0 1 1 2 0v3a1 1 0 1 1-2 0v-3Z",
  success:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm3.7-9.3a1 1 0 0 0-1.4-1.4L9 10.6 7.7 9.3a1 1 0 0 0-1.4 1.4l2 2a1 1 0 0 0 1.4 0l4-4Z",
  warning:
    "M8.3 3.2a2 2 0 0 1 3.4 0l5.5 9.6A2 2 0 0 1 15.5 16h-11a2 2 0 0 1-1.7-3.2l5.5-9.6ZM10 7a1 1 0 0 0-1 1v3a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1Zm0 7.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z",
  danger:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v4a1 1 0 1 1-2 0V7Zm1 8a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z",
};
</script>

<template>
  <div
    :role="role"
    class="flex items-start gap-3 rounded-md border-l-4 p-4 font-sans text-base"
    :class="toneClasses[tone]"
  >
    <svg
      class="mt-0.5 h-5 w-5 shrink-0"
      :class="iconClasses[tone]"
      viewBox="0 0 20 20"
      fill="currentColor"
      aria-hidden="true"
    >
      <!-- evenodd: el signo es un hueco del círculo; sin él, el de éxito sale macizo. -->
      <path fill-rule="evenodd" clip-rule="evenodd" :d="icons[tone]" />
    </svg>
    <div class="flex min-w-0 flex-1 flex-col gap-2">
      <p class="font-semibold"><SupportText :text="title" /></p>
      <div v-if="$slots.default" class="text-sm"><slot /></div>
      <div v-if="$slots.actions" class="flex flex-wrap gap-2"><slot name="actions" /></div>
    </div>
    <button
      v-if="dismissible"
      type="button"
      class="focus-ring -my-2 -mr-2 inline-flex min-h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-text hover-hover:hover:bg-surface-alt"
      :aria-label="dismissLabel"
      @click="$emit('close')"
    >
      <svg class="h-5 w-5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
        <path
          d="M5.3 5.3a1 1 0 0 1 1.4 0L10 8.6l3.3-3.3a1 1 0 1 1 1.4 1.4L11.4 10l3.3 3.3a1 1 0 0 1-1.4 1.4L10 11.4l-3.3 3.3a1 1 0 0 1-1.4-1.4L8.6 10 5.3 6.7a1 1 0 0 1 0-1.4Z"
        />
      </svg>
    </button>
  </div>
</template>
