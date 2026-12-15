<script setup lang="ts">
// Totales de una versión (docs/07 §5.6, RN-02, RN-03, RN-F-13). Todas las cifras vienen del
// servidor; con el IVA pendiente no hay «Total», sino «Total sin IVA». El tipo de IVA es un
// resultado de la regla, no un selector, y se explica en «¿Por qué?».
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { formatMoney, formatQuantity } from "@/lib/format";
import type { QuoteTotals } from "./api";

const props = defineProps<{
  totals: QuoteTotals;
  /** Importes atenuados mientras llega la respuesta del servidor. */
  calculating?: boolean;
  /** Importes atenuados porque no son los de lo escrito (sin guardar, con error o sin conexión). */
  stale?: boolean;
  /** Muestra «Completar» en el aviso de IVA pendiente (en la ficha de solo lectura, no). */
  completable?: boolean;
}>();
const emit = defineEmits<{ complete: [field: "recipient_type" | "dwelling_over_two_years"] }>();
const { t } = useI18n();

const pending = computed(() => props.totals.vat_status === "pending");
const manyRates = computed(() => props.totals.breakdown.length > 1);
const rate = (value: string) => formatQuantity(value);
const reasons = computed(() => {
  if (props.totals.rate_reasons.length) return props.totals.rate_reasons;
  return props.totals.works_rate === "10.00" || props.totals.works_rate === "10" ? ["reduced"] : [];
});
const materialOver = computed(() => props.totals.rate_reasons.includes("material_over_limit"));
const materialNear = computed(() => props.totals.material_near_limit && !materialOver.value);
const pct = computed(() => formatQuantity(props.totals.material_share_pct));
const pendingField = computed(() =>
  props.totals.vat_pending_reason === "dwelling" ? "dwelling_over_two_years" : "recipient_type",
);
</script>

<template>
  <section
    class="flex flex-col gap-2"
    :aria-busy="calculating || undefined"
    data-testid="quote-totals"
  >
    <dl class="flex flex-col gap-1" :class="calculating || stale ? 'opacity-60' : ''">
      <div class="flex items-baseline justify-between gap-3">
        <dt class="text-text">{{ t("quotes.totals.base") }}</dt>
        <dd class="num text-text">{{ formatMoney(totals.base) }}</dd>
      </div>

      <template v-if="pending">
        <div class="flex items-baseline justify-between gap-3">
          <dt class="text-text">{{ t("quotes.totals.vatPending") }}</dt>
          <dd class="num text-muted">—</dd>
        </div>
      </template>
      <template v-else>
        <div
          v-for="row in totals.breakdown"
          :key="row.rate"
          class="flex items-baseline justify-between gap-3"
        >
          <dt class="text-text">
            {{
              manyRates
                ? t("quotes.totals.vatOn", { rate: rate(row.rate), base: formatMoney(row.base) })
                : t("quotes.totals.vat", { rate: rate(row.rate) })
            }}
          </dt>
          <dd class="num text-text">{{ formatMoney(row.amount) }}</dd>
        </div>
      </template>

      <div class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2">
        <dt class="text-lg font-semibold text-text">
          {{ pending ? t("quotes.totals.totalNoVat") : t("quotes.totals.total") }}
        </dt>
        <dd class="num text-2xl font-bold text-text" data-testid="total">
          {{ formatMoney(pending ? totals.base : totals.total) }}
        </dd>
      </div>
    </dl>
    <p v-if="calculating" class="text-sm text-muted">{{ t("quotes.totals.calculating") }}</p>

    <BaseAlert v-if="pending" tone="warning" :title="t('quotes.totals.vatPending')">
      {{
        totals.vat_pending_reason === "dwelling"
          ? t("quotes.totals.vatPendingDwelling")
          : t("quotes.totals.vatPendingHint")
      }}
      <template v-if="completable" #actions>
        <BaseButton variant="secondary" @click="emit('complete', pendingField)">
          {{ t("quotes.totals.complete") }}
        </BaseButton>
      </template>
    </BaseAlert>

    <template v-else>
      <div v-if="totals.works_rate" class="flex flex-col gap-1">
        <p class="text-text">
          {{ t("quotes.totals.vatOfWork", { rate: rate(totals.works_rate) }) }}
        </p>
        <BaseDisclosure v-if="reasons.length" :label="t('quotes.totals.why')">
          <ul class="flex flex-col gap-1 text-sm text-text">
            <li v-for="r in reasons" :key="r">{{ t(`quotes.totals.reason.${r}`) }}</li>
          </ul>
        </BaseDisclosure>
      </div>
      <BaseAlert v-if="manyRates" tone="info" :title="t('quotes.totals.twoRates')" quiet />
    </template>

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
  </section>
</template>
