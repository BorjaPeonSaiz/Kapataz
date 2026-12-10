<script setup lang="ts">
import { useId } from "vue";

defineProps<{
  /** Texto del botón; no cambia al abrir. */
  label: string;
}>();

const open = defineModel<boolean>({ default: false });
const regionId = `disclosure-${useId()}`;
</script>

<template>
  <div>
    <button
      type="button"
      class="focus-ring inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-full border-2 border-border-strong bg-transparent px-4 font-sans text-base font-semibold text-text hover-hover:hover:bg-surface-alt active:bg-surface-alt"
      :aria-expanded="open"
      :aria-controls="open ? regionId : undefined"
      @click="open = !open"
    >
      <span>{{ label }}</span>
      <svg
        class="h-5 w-5 shrink-0 transition-transform motion-reduce:transition-none"
        :class="open ? 'rotate-180' : ''"
        viewBox="0 0 20 20"
        fill="currentColor"
        aria-hidden="true"
      >
        <path
          fill-rule="evenodd"
          d="M5.3 7.3a1 1 0 0 1 1.4 0L10 10.6l3.3-3.3a1 1 0 1 1 1.4 1.4l-4 4a1 1 0 0 1-1.4 0l-4-4a1 1 0 0 1 0-1.4Z"
          clip-rule="evenodd"
        />
      </svg>
    </button>
    <!-- Plegado no se renderiza: el lector de pantalla no lo recorre. -->
    <div v-if="open" :id="regionId" class="mt-2">
      <slot />
    </div>
  </div>
</template>
