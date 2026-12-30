<script setup lang="ts">
// Estado del guardado automático, en la cabecera del editor (docs/07 §5.2): el texto, «Guardar
// ahora» si algo lo ha parado y una sola región educada para el total y los avisos puntuales.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import type { SaveState } from "./useDocumentDraft";

const props = defineProps<{
  state: SaveState;
  text: string;
  announcement: string;
  readonly: boolean;
}>();
const emit = defineEmits<{ save: [] }>();
const { t } = useI18n();

const stopped = computed(() => ["offline", "error", "invalid"].includes(props.state));
const warn = computed(() => ["offline", "invalid"].includes(props.state));
</script>

<template>
  <div class="flex flex-wrap items-center gap-2">
    <p
      role="status"
      aria-live="off"
      class="text-sm"
      :class="warn ? 'font-semibold text-warning' : 'text-muted'"
      data-testid="save-status"
    >
      {{ text }}
    </p>
    <BaseButton v-if="stopped && !readonly" write variant="ghost" @click="emit('save')">
      {{ t("quotes.editor.save.saveNow") }}
    </BaseButton>
  </div>
  <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="live">
    {{ announcement }}
  </p>
</template>
