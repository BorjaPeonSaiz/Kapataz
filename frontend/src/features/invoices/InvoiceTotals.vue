<script setup lang="ts">
// Totales de una factura (docs/08 §8.2 y §8.4): los comunes, la retención, la garantía, lo que hay
// que pagar y los avisos. La SPA no calcula (CA-FA-19). Las restas llevan «menos» para el lector
// de pantalla, no solo el signo; en una rectificativa por diferencias son negativas y se suman
// (R8-F-04). Los avisos salen de códigos del servidor, en el orden de §8.4.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import DocumentTotals from "@/components/editor/DocumentTotals.vue";
import type { VatField } from "@/components/editor/totals";
import { formatDate, formatMoney, formatQuantity } from "@/lib/format";
import type { Invoice } from "./api";

const props = defineProps<{
  invoice: Pick<
    Invoice,
    "totals" | "warnings" | "pending_excess" | "final" | "guarantee" | "withholding_pct"
  >;
  calculating?: boolean;
  stale?: boolean;
  completable?: boolean;
}>();
const emit = defineEmits<{ complete: [field: VatField] }>();
const { t } = useI18n();

const totals = computed(() => props.invoice.totals);
const withholding = computed(() => Number(totals.value.withholding) !== 0);
const guarantee = computed(() => Number(totals.value.guarantee) !== 0);
const ORDER = [
  "material_over_limit",
  "material_near_limit",
  "extra_vat_due",
  "bank_payment_required",
  "exceeds_pending",
] as const;
const warnings = computed(() =>
  ORDER.filter((w) => props.invoice.warnings.includes(w)).map((w) => {
    switch (w) {
      case "material_over_limit":
        return { key: w, text: t("invoices.warning.material_over_limitShort") };
      case "material_near_limit":
        return { key: w, text: t("invoices.warning.material_near_limitShort") };
      case "extra_vat_due":
        return {
          key: w,
          text: t("invoices.warning.extra_vat_due", {
            amount: formatMoney(props.invoice.final?.extra_vat ?? null),
          }),
        };
      case "exceeds_pending":
        return {
          key: w,
          text: t("invoices.warning.exceeds_pending", {
            pending: formatMoney(props.invoice.pending_excess?.pending ?? null),
            excess: formatMoney(props.invoice.pending_excess?.excess ?? null),
          }),
        };
      default:
        return { key: w, text: t(`invoices.warning.${w}`) };
    }
  }),
);
</script>

<template>
  <DocumentTotals
    scope="invoices"
    :totals="totals"
    :calculating="calculating"
    :stale="stale"
    :completable="completable"
    data-testid="invoice-totals"
    @complete="(field) => emit('complete', field)"
  >
    <template #rows>
      <div v-if="withholding" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">
          {{ t("invoices.totals.withholding") }}
          <template v-if="invoice.withholding_pct">
            {{ formatQuantity(invoice.withholding_pct) }} %
          </template>
        </dt>
        <dd class="text-text" data-testid="withholding">
          <SignedAmount :value="totals.withholding" subtract />
        </dd>
      </div>
      <div v-if="guarantee" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">
          {{ t("invoices.totals.guarantee") }}
          <template v-if="invoice.guarantee">
            {{ formatQuantity(invoice.guarantee.rate_pct) }} %,
            {{ formatDate(invoice.guarantee.due_date) }}
          </template>
        </dt>
        <dd class="text-text" data-testid="guarantee">
          <SignedAmount :value="totals.guarantee" subtract />
        </dd>
      </div>
      <div
        v-if="(withholding || guarantee) && totals.amount_due !== null"
        class="flex items-baseline justify-between gap-3"
      >
        <dt class="text-lg font-semibold text-text">{{ t("invoices.totals.due") }}</dt>
        <dd class="text-xl font-bold text-text" data-testid="amount-due">
          <SignedAmount :value="totals.amount_due" />
        </dd>
      </div>
    </template>
    <BaseAlert
      v-for="w in warnings"
      :key="w.key"
      :tone="w.key === 'bank_payment_required' ? 'info' : 'warning'"
      quiet
      :title="w.text"
      :data-warning="w.key"
    />
  </DocumentTotals>
</template>
