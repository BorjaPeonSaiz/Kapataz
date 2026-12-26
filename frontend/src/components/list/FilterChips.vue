<script setup lang="ts" generic="F extends string">
// Fichas de filtro de un listado (docs/07 §4): una sola activa, con su recuento si se sabe.
export type FilterOption<K extends string> = {
  key: K;
  label: string;
  count?: number;
  /** En el móvil ocupa su propia fila. */
  ownRow?: boolean;
};

defineProps<{ label: string; options: FilterOption<F>[]; active: F }>();
const emit = defineEmits<{ select: [key: F] }>();
</script>

<template>
  <div role="group" :aria-label="label" class="flex flex-wrap gap-2">
    <button
      v-for="o in options"
      :key="o.key"
      type="button"
      :aria-pressed="active === o.key"
      class="focus-ring min-h-11 rounded-full border-2 px-4"
      :class="[
        active === o.key
          ? 'border-primary bg-primary text-on-primary'
          : 'border-border-strong bg-surface-alt text-text',
        o.ownRow ? 'basis-full sm:basis-auto' : '',
      ]"
      @click="emit('select', o.key)"
    >
      {{ o.label }}
      <span v-if="o.count !== undefined" class="num">({{ o.count }})</span>
    </button>
  </div>
</template>
