<script setup lang="ts">
// Datos que faltan para enviar un presupuesto (docs/07 §6.3, D5). Los textos salen del código del
// campo; nunca del servidor. Un código desconocido da una frase genérica.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BasePanel from "@/components/base/MissingDataPanel.vue";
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
    case "issuer":
      return t("quotes.missing.issuer");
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

const keyOf = (item: MissingItem, i: number) => `${item.field}-${item.line_id ?? i}`;
const items = computed(() =>
  props.missing.map((item, i) => ({ key: keyOf(item, i), label: label(item) })),
);
function complete(key: string) {
  const item = props.missing.find((m, i) => keyOf(m, i) === key);
  if (item) emit("complete", item);
}
</script>

<template>
  <BasePanel
    :title="t('quotes.missing.title')"
    :note="t('quotes.missing.none')"
    :complete-label="t('quotes.missing.complete')"
    :items="items"
    @complete="complete"
  />
</template>
