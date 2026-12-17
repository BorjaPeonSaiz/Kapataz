<script setup lang="ts">
// Totales de una factura (docs/08 §8.2 y §8.4, RN-02, RN-F-13). Todas las cifras vienen del
// servidor: la SPA no calcula (CA-FA-19). El tipo de IVA es un resultado y se explica en «¿Por
// qué?» (CA-FA-16). Las restas (retención, garantía) llevan «menos» para el lector de pantalla,
// no solo el signo. Los avisos salen de códigos del servidor, en el orden de §8.4.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { formatDate, formatMoney, formatQuantity } from "@/lib/format";
import type { Invoice } from "./api";

const props = defineProps<{
  invoice: Pick<
    Invoice,
    "totals" | "warnings" | "pending_excess" | "final" | "guarantee" | "withholding_pct"
  >;
  calculating?: boolean;
  stale?: boolean;
  /** Muestra «Completar» en el aviso de IVA sin decidir (en la ficha, no). */
  completable?: boolean;
}>();
const emit = defineEmits<{ complete: [field: "recipient_type" | "dwelling_over_two_years"] }>();
const { t } = useI18n();

const totals = computed(() => props.invoice.totals);
const pending = computed(() => totals.value.vat_status === "pending");
const manyRates = computed(() => totals.value.breakdown.length > 1);
const rate = (value: string) => formatQuantity(value);
const reverseCharge = computed(() => totals.value.breakdown.some((r) => r.rate === null));
const withholding = computed(() => Number(totals.value.withholding) > 0);
const guarantee = computed(() => Number(totals.value.guarantee) > 0);
const reasons = computed(() => {
  if (totals.value.rate_reasons.length) return totals.value.rate_reasons;
  return totals.value.works_rate !== null && Number(totals.value.works_rate) === 10
    ? ["reduced"]
    : [];
});
const pendingField = computed(() =>
  totals.value.vat_pending_reason === "dwelling" ? "dwelling_over_two_years" : "recipient_type",
);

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
  <section
    class="flex flex-col gap-2"
    :aria-busy="calculating || undefined"
    data-testid="invoice-totals"
  >
    <dl class="flex flex-col gap-1" :class="calculating || stale ? 'opacity-60' : ''">
      <div class="flex items-baseline justify-between gap-3">
        <dt class="text-text">{{ t("invoices.totals.base") }}</dt>
        <dd class="num text-text" data-testid="base">{{ formatMoney(totals.base) }}</dd>
      </div>

      <div v-if="pending" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">{{ t("invoices.totals.vatPending") }}</dt>
        <dd class="num text-muted">—</dd>
      </div>
      <template v-else>
        <div
          v-for="row in totals.breakdown"
          :key="row.rate ?? 'isp'"
          class="flex items-baseline justify-between gap-3"
        >
          <dt class="text-text">
            <template v-if="row.rate === null">{{ t("invoices.totals.reverseCharge") }}</template>
            <template v-else-if="manyRates">
              {{
                t("invoices.totals.vatOn", { rate: rate(row.rate), base: formatMoney(row.base) })
              }}
            </template>
            <template v-else>{{ t("invoices.totals.vat", { rate: rate(row.rate) }) }}</template>
          </dt>
          <dd class="num text-text">{{ formatMoney(row.amount) }}</dd>
        </div>
      </template>

      <div class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2">
        <dt class="text-lg font-semibold text-text">
          {{ pending ? t("invoices.totals.totalNoVat") : t("invoices.totals.total") }}
        </dt>
        <dd class="num text-2xl font-bold text-text" data-testid="total">
          {{ formatMoney(pending ? totals.base : totals.total) }}
        </dd>
      </div>

      <div v-if="withholding" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">
          {{ t("invoices.totals.withholding") }}
          <template v-if="invoice.withholding_pct">{{ rate(invoice.withholding_pct) }} %</template>
        </dt>
        <dd class="num text-text" data-testid="withholding">
          <span class="sr-only">{{ t("common.minus") }} </span><span aria-hidden="true">−</span
          >{{ formatMoney(totals.withholding) }}
        </dd>
      </div>
      <div v-if="guarantee" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">
          {{ t("invoices.totals.guarantee") }}
          <template v-if="invoice.guarantee">
            {{ rate(invoice.guarantee.rate_pct) }} %, {{ formatDate(invoice.guarantee.due_date) }}
          </template>
        </dt>
        <dd class="num text-text" data-testid="guarantee">
          <span class="sr-only">{{ t("common.minus") }} </span><span aria-hidden="true">−</span
          >{{ formatMoney(totals.guarantee) }}
        </dd>
      </div>
      <div
        v-if="(withholding || guarantee) && totals.amount_due !== null"
        class="flex items-baseline justify-between gap-3"
      >
        <dt class="text-lg font-semibold text-text">{{ t("invoices.totals.due") }}</dt>
        <dd class="num text-xl font-bold text-text" data-testid="amount-due">
          {{ formatMoney(totals.amount_due) }}
        </dd>
      </div>
    </dl>
    <p v-if="calculating" class="text-sm text-muted">{{ t("quotes.totals.calculating") }}</p>

    <BaseAlert v-if="pending" tone="warning" :title="t('invoices.totals.vatPending')">
      {{
        totals.vat_pending_reason === "dwelling"
          ? t("invoices.totals.vatPendingDwelling")
          : t("invoices.totals.vatPendingRecipient")
      }}
      <template v-if="completable" #actions>
        <BaseButton variant="secondary" @click="emit('complete', pendingField)">
          {{ t("invoices.totals.complete") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <div v-else-if="totals.works_rate && !reverseCharge" class="flex flex-col gap-1">
      <p class="text-text">{{ t("quotes.totals.vatOfWork", { rate: rate(totals.works_rate) }) }}</p>
      <BaseDisclosure v-if="reasons.length" :label="t('quotes.totals.why')">
        <ul class="flex flex-col gap-1 text-sm text-text">
          <li v-for="r in reasons" :key="r">{{ t(`quotes.totals.reason.${r}`) }}</li>
        </ul>
      </BaseDisclosure>
    </div>

    <BaseAlert
      v-for="w in warnings"
      :key="w.key"
      :tone="w.key === 'bank_payment_required' ? 'info' : 'warning'"
      quiet
      :title="w.text"
      :data-warning="w.key"
    />
  </section>
</template>
