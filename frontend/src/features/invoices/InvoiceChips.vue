<script setup lang="ts">
// Los chips de una factura (docs/08 §3.3): icono y texto, nunca solo color.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseBadge from "@/components/base/BaseBadge.vue";
import { invoiceChips, type ChipInput } from "./status";

const props = defineProps<{ invoice: ChipInput }>();
const { t } = useI18n();
const chips = computed(() => invoiceChips(props.invoice));
const text = (key: string, days?: number) =>
  key === "overdue" ? t("invoices.chip.overdue", { days }, days ?? 0) : t(`invoices.chip.${key}`);
</script>

<template>
  <span class="inline-flex flex-wrap gap-1">
    <BaseBadge
      v-for="chip in chips"
      :key="chip.key"
      :tone="chip.tone"
      :icon="chip.icon"
      :class="chip.muted ? 'opacity-80' : ''"
      :data-chip="chip.key"
    >
      {{ text(chip.key, chip.days) }}
    </BaseBadge>
  </span>
</template>
