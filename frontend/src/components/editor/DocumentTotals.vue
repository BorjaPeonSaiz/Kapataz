<script setup lang="ts">
// Base, IVA y total de un documento (docs/07 §5.6, docs/08 §8.4, RN-02, RN-03, RN-F-13). Todas
// las cifras vienen del servidor; con el IVA pendiente no hay «Total», sino «Total sin IVA». El
// tipo de IVA es un resultado de la regla, no un selector, y se explica en «¿Por qué?».
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import { formatMoney, formatQuantity } from "@/lib/format";
import type { TotalsFigures, VatField } from "./totals";

const props = defineProps<{
  totals: TotalsFigures;
  /** De qué documento son los textos: `quotes.totals` o `invoices.totals`. */
  scope: "quotes" | "invoices";
  /** Importes atenuados mientras llega la respuesta del servidor. */
  calculating?: boolean;
  /** Importes atenuados porque no son los de lo escrito (sin guardar, con error o sin conexión). */
  stale?: boolean;
  /** Muestra «Completar» en el aviso de IVA pendiente (en la ficha de solo lectura, no). */
  completable?: boolean;
}>();
const emit = defineEmits<{ complete: [field: VatField] }>();
defineSlots<{
  /** Filas tras el total (retención, garantía…). */
  rows?(): unknown;
  /** Avisos propios del documento. */
  default?(): unknown;
}>();
const { t } = useI18n();

const label = (key: string, values: Record<string, string> = {}) =>
  t(`${props.scope}.totals.${key}`, values);
const pending = computed(() => props.totals.vat_status === "pending");
const manyRates = computed(() => props.totals.breakdown.length > 1);
const reverseCharge = computed(() => props.totals.breakdown.some((r) => r.rate === null));
const byDwelling = computed(() => props.totals.vat_pending_reason === "dwelling");
const reasons = computed(() => {
  if (props.totals.rate_reasons.length) return props.totals.rate_reasons;
  return props.totals.works_rate !== null && Number(props.totals.works_rate) === 10
    ? ["reduced"]
    : [];
});

function vatLabel(row: TotalsFigures["breakdown"][number]): string {
  if (row.rate === null) return t("invoices.totals.reverseCharge");
  const rate = formatQuantity(row.rate);
  return manyRates.value
    ? label("vatOn", { rate, base: formatMoney(row.base) })
    : label("vat", { rate });
}
</script>

<template>
  <section class="flex flex-col gap-2" :aria-busy="calculating || undefined">
    <dl class="flex flex-col gap-1" :class="calculating || stale ? 'opacity-60' : ''">
      <div class="flex items-baseline justify-between gap-3">
        <dt class="text-text">{{ label("base") }}</dt>
        <dd class="text-text" data-testid="base"><SignedAmount :value="totals.base" /></dd>
      </div>

      <div v-if="pending" class="flex items-baseline justify-between gap-3">
        <dt class="text-text">{{ label("vatPending") }}</dt>
        <dd class="num text-muted">—</dd>
      </div>
      <template v-else>
        <div
          v-for="row in totals.breakdown"
          :key="row.rate ?? 'isp'"
          class="flex items-baseline justify-between gap-3"
        >
          <dt class="text-text">{{ vatLabel(row) }}</dt>
          <dd class="text-text"><SignedAmount :value="row.amount" /></dd>
        </div>
      </template>

      <div class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2">
        <dt class="text-lg font-semibold text-text">
          {{ pending ? label("totalNoVat") : label("total") }}
        </dt>
        <dd class="text-2xl font-bold text-text" data-testid="total">
          <SignedAmount :value="pending ? totals.base : totals.total" />
        </dd>
      </div>
      <slot name="rows" />
    </dl>
    <p v-if="calculating" class="text-sm text-muted">{{ t("quotes.totals.calculating") }}</p>

    <BaseAlert v-if="pending" tone="warning" :title="label('vatPending')">
      {{ byDwelling ? label("vatPendingDwelling") : label("vatPendingRecipient") }}
      <template v-if="completable" #actions>
        <BaseButton
          variant="secondary"
          @click="emit('complete', byDwelling ? 'dwelling_over_two_years' : 'recipient_type')"
        >
          {{ label("complete") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <div v-else-if="totals.works_rate && !reverseCharge" class="flex flex-col gap-1">
      <p class="text-text">
        {{ t("quotes.totals.vatOfWork", { rate: formatQuantity(totals.works_rate) }) }}
      </p>
      <BaseDisclosure v-if="reasons.length" :label="t('quotes.totals.why')">
        <ul class="flex flex-col gap-1 text-sm text-text">
          <li v-for="r in reasons" :key="r">{{ t(`quotes.totals.reason.${r}`) }}</li>
        </ul>
      </BaseDisclosure>
    </div>
    <slot />
  </section>
</template>
