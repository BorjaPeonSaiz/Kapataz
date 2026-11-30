<script setup lang="ts">
// Hoja de confirmación (docs/05 §5.4 y §5.2): foco inicial en la acción segura, Escape cancela.
import { nextTick, onMounted, ref } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";

defineProps<{
  title: string;
  body?: string;
  confirmLabel: string;
  cancelLabel: string;
  /** Acción intermedia opcional (p. ej. «Guardar» entre «Salir sin guardar» y «Seguir editando»). */
  extraLabel?: string;
  danger?: boolean;
}>();
const emit = defineEmits<{ confirm: []; cancel: []; extra: [] }>();

const cancel = ref<InstanceType<typeof BaseButton> | null>(null);
onMounted(async () => {
  await nextTick();
  (cancel.value?.$el as HTMLElement | undefined)?.focus();
});
</script>

<template>
  <div
    class="fixed inset-0 z-50 flex items-end justify-center bg-text/40 p-4 sm:items-center"
    @keydown.esc="emit('cancel')"
  >
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="sheet-title"
      class="w-full max-w-md rounded-lg bg-surface p-5 shadow-3"
    >
      <h2 id="sheet-title" class="font-display text-xl text-text">{{ title }}</h2>
      <p v-if="body" class="mt-2 text-text">{{ body }}</p>
      <div class="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <BaseButton ref="cancel" variant="secondary" @click="emit('cancel')">
          {{ cancelLabel }}
        </BaseButton>
        <BaseButton v-if="extraLabel" variant="secondary" @click="emit('extra')">
          {{ extraLabel }}
        </BaseButton>
        <BaseButton :variant="danger ? 'danger' : 'primary'" @click="emit('confirm')">
          {{ confirmLabel }}
        </BaseButton>
      </div>
    </div>
  </div>
</template>
