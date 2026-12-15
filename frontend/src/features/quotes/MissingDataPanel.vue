<script setup lang="ts">
// Datos que faltan para enviar (docs/07 §6.3, D5). Los textos salen del código del campo; nunca
// del servidor. Un código desconocido da una frase genérica. No desaparece por tiempo: se retira
// cuando el servidor deja de listar faltas.
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import type { MissingItem } from "@/api/result";

const props = defineProps<{
  missing: MissingItem[];
  /** Concepto de cada línea por id, para «El precio de «…»». */
  lines: { id: string | null; description: string }[];
}>();
const emit = defineEmits<{ complete: [item: MissingItem] }>();
const { t } = useI18n();

function label(item: MissingItem): string {
  switch (item.field) {
    case "recipient_type":
      return t("quotes.missing.recipient");
    case "dwelling_over_two_years":
      return t("quotes.missing.dwelling");
    case "lines":
      return t("quotes.missing.lines");
    case "line_price": {
      const concept = props.lines.find((l) => l.id === item.line_id)?.description.trim();
      return concept
        ? t("quotes.missing.linePrice", { concept })
        : t("quotes.missing.linePriceUntitled");
    }
    default:
      return t("quotes.missing.unknown");
  }
}
</script>

<template>
  <section
    v-if="missing.length"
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
      {{ t("quotes.missing.title") }}
    </h2>
    <ul class="flex flex-col gap-2">
      <li
        v-for="(item, i) in missing"
        :key="`${item.field}-${item.line_id ?? i}`"
        class="flex flex-wrap items-center justify-between gap-2 text-text"
      >
        <span class="min-w-0 break-words">{{ label(item) }}</span>
        <BaseButton variant="secondary" @click="emit('complete', item)">
          {{ t("quotes.missing.complete") }}<span class="sr-only">: {{ label(item) }}</span>
        </BaseButton>
      </li>
    </ul>
    <p class="text-sm text-text">{{ t("quotes.missing.none") }}</p>
  </section>
</template>
