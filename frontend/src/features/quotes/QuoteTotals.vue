<script setup lang="ts">
// Totales de una versión (docs/07 §5.6): los comunes y los avisos del presupuesto (dos tipos de
// IVA, límite del material y líneas sin precio).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import DocumentTotals from "@/components/editor/DocumentTotals.vue";
import type { VatField } from "@/components/editor/totals";
import { formatQuantity } from "@/lib/format";
import type { QuoteTotals } from "./api";

const props = defineProps<{
  totals: QuoteTotals;
  calculating?: boolean;
  stale?: boolean;
  completable?: boolean;
}>();
const emit = defineEmits<{ complete: [field: VatField] }>();
const { t } = useI18n();

const manyRates = computed(
  () => props.totals.vat_status !== "pending" && props.totals.breakdown.length > 1,
);
const materialOver = computed(() => props.totals.rate_reasons.includes("material_over_limit"));
const materialNear = computed(() => props.totals.material_near_limit && !materialOver.value);
const pct = computed(() => formatQuantity(props.totals.material_share_pct));
</script>

<template>
  <DocumentTotals
    scope="quotes"
    :totals="totals"
    :calculating="calculating"
    :stale="stale"
    :completable="completable"
    data-testid="quote-totals"
    @complete="(field) => emit('complete', field)"
  >
    <BaseAlert v-if="manyRates" tone="info" :title="t('quotes.totals.twoRates')" quiet />
    <BaseAlert
      v-if="materialOver"
      tone="warning"
      :title="t('quotes.totals.materialOver', { pct })"
      quiet
    />
    <BaseAlert
      v-else-if="materialNear"
      tone="warning"
      :title="t('quotes.totals.materialNear', { pct })"
      quiet
    />
    <p v-if="totals.unpriced_lines > 0" class="text-sm text-warning">
      {{ t("quotes.totals.unpriced", { count: totals.unpriced_lines }, totals.unpriced_lines) }}
    </p>
  </DocumentTotals>
</template>
