<script setup lang="ts">
// Lo que falta para enviar un presupuesto o emitir una factura (docs/07 §6.3, docs/08 §9). Cada
// pantalla pone los textos a partir del código del servidor; aquí no se interpreta ninguno. No
// desaparece por tiempo: se retira cuando el servidor deja de listar faltas.
import BaseButton from "@/components/base/BaseButton.vue";

export type MissingEntry = { key: string; label: string };

defineProps<{
  title: string;
  /** Frase final: qué no ha pasado («No se ha enviado nada.»). */
  note: string;
  completeLabel: string;
  items: MissingEntry[];
}>();
const emit = defineEmits<{ complete: [key: string] }>();
</script>

<template>
  <section
    v-if="items.length"
    role="alert"
    class="flex flex-col gap-3 rounded-md border-l-4 border-warning bg-warning-bg p-4"
    data-testid="missing-panel"
  >
    <h2 class="flex items-center gap-2 font-sans text-base font-semibold text-text">
      <svg
        class="h-5 w-5 shrink-0 text-warning"
        viewBox="0 0 20 20"
        fill="currentColor"
        aria-hidden="true"
      >
        <path
          d="M8.3 3.2a2 2 0 0 1 3.4 0l5.5 9.6A2 2 0 0 1 15.5 16h-11a2 2 0 0 1-1.7-3.2l5.5-9.6ZM10 7a1 1 0 0 0-1 1v3a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1Zm0 7.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
        />
      </svg>
      {{ title }}
    </h2>
    <ul class="flex flex-col gap-2">
      <li
        v-for="item in items"
        :key="item.key"
        class="flex flex-wrap items-center justify-between gap-2 text-text"
      >
        <span class="min-w-0 break-words">{{ item.label }}</span>
        <BaseButton variant="secondary" @click="emit('complete', item.key)">
          {{ completeLabel }}<span class="sr-only">: {{ item.label }}</span>
        </BaseButton>
      </li>
    </ul>
    <p class="text-sm text-text">{{ note }}</p>
  </section>
</template>
