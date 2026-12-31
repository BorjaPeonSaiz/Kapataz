<script setup lang="ts">
// Estado del guardado automático, en la cabecera del editor (docs/07 §5.2): el texto y una sola
// región educada para el total y los avisos puntuales. «Guardar» está en la barra de abajo.
import { computed } from "vue";
import type { SaveState } from "./useDocumentDraft";

const props = defineProps<{
  state: SaveState;
  text: string;
  announcement: string;
}>();

const warn = computed(() => ["offline", "invalid"].includes(props.state));
</script>

<template>
  <p
    role="status"
    aria-live="off"
    class="text-sm"
    :class="warn ? 'font-semibold text-warning' : 'text-muted'"
    data-testid="save-status"
  >
    {{ text }}
  </p>
  <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="live">
    {{ announcement }}
  </p>
</template>
