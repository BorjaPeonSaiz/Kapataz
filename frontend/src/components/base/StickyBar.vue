<script setup lang="ts">
// Barra de acción anclada abajo en móvil (docs/07 §11.1): el primario queda al alcance del
// pulgar. Con el teclado en pantalla abierto (altura útil < 420 px) deja de ser fija y pasa al
// final del contenido para no tapar el campo enfocado (CA-PR-117). En portátil no se ancla.
import { useShortViewport } from "@/features/chat/useShortViewport";

defineProps<{ label?: string }>();
const short = useShortViewport();
</script>

<template>
  <div
    :aria-label="label"
    :role="label ? 'group' : undefined"
    class="border-t border-border bg-surface px-4 py-3"
    :class="
      short
        ? 'mt-4'
        : 'fixed inset-x-0 bottom-0 z-30 shadow-2 lg:static lg:border-0 lg:p-0 lg:shadow-none'
    "
    data-testid="sticky-bar"
  >
    <div class="mx-auto flex max-w-column items-center justify-between gap-3 lg:max-w-none">
      <slot />
    </div>
  </div>
</template>
