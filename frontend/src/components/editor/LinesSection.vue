<script setup lang="ts">
// Las líneas de un borrador (docs/07 §5.4): título, aviso de la línea quitada con «Deshacer»,
// tarjetas (ranura por defecto) y botón de añadir.
import { useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";

defineProps<{
  title: string;
  /** Qué se dice cuando no hay ninguna línea. */
  emptyText: string;
  count: number;
  /** Concepto de la línea recién quitada; `null` si no hay nada que deshacer. */
  removed: string | null;
  /** Texto del botón de añadir; sin él no se puede. */
  addLabel?: string;
}>();
const emit = defineEmits<{ add: []; undo: [] }>();
defineSlots<{ default(): unknown; before?(): unknown; after?(): unknown }>();
const { t } = useI18n();
const titleId = `lines-${useId()}`;
</script>

<template>
  <section class="flex flex-col gap-3" :aria-labelledby="titleId">
    <h2 :id="titleId" class="font-display text-xl text-text">{{ title }}</h2>
    <BaseAlert
      v-if="removed !== null"
      tone="info"
      quiet
      :title="t('quotes.lines.removed', { concept: removed || t('quotes.lines.untitled') })"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="emit('undo')">
          {{ t("quotes.lines.undo") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <slot name="before" />
    <p v-if="!count" class="text-muted">{{ emptyText }}</p>
    <ul v-else class="flex flex-col gap-2" :aria-label="title">
      <slot />
    </ul>
    <div>
      <BaseButton v-if="addLabel" variant="secondary" data-add-line @click="emit('add')">
        + {{ addLabel }}
      </BaseButton>
    </div>
    <slot name="after" />
  </section>
</template>
