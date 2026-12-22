<script setup lang="ts">
// Contenido de la tarjeta de `proponer_presupuesto` (docs/07 §8): cliente nuevo, asunto, líneas
// con su origen y totales. Con `folded`, solo las líneas plegadas, para una propuesta que ya no
// se puede confirmar.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import type { PriceSource } from "@/features/quotes/api";
import PriceOrigin from "@/features/quotes/PriceOrigin.vue";
import { formatMoney } from "@/lib/format";
import type { ProposedQuote } from "./proposal";

const VISIBLE_LINES = 5;

const props = defineProps<{ quote: ProposedQuote; folded?: boolean }>();
const { t } = useI18n();

type Row = AmountRow & { source: PriceSource; isMaterial: boolean };
const rows = computed<Row[]>(() =>
  props.quote.lines.map((l) => ({
    id: String(l.position),
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unit_price,
    discount: null,
    amount: l.amount,
    source: l.price_source,
    isMaterial: l.is_material,
  })),
);
const first = computed(() => rows.value.slice(0, VISIBLE_LINES));
const rest = computed(() => rows.value.slice(VISIBLE_LINES));
const sourceOf = (row: AmountRow) => (row as Row).source;
const isMaterial = (row: AmountRow) => (row as Row).isMaterial;
const allLines = computed(() =>
  t("chat.proposal.moreLines", { count: rows.value.length }, rows.value.length),
);
const unpriced = computed(() => props.quote.totals.unpriced_lines ?? 0);
</script>

<template>
  <BaseDisclosure v-if="folded" :label="allLines">
    <AmountTable :rows="rows" :caption="t('chat.proposal.lines')">
      <template #origin="{ row }"><PriceOrigin :source="sourceOf(row)" /></template>
    </AmountTable>
  </BaseDisclosure>

  <template v-else>
    <p
      v-if="quote.customer.is_new"
      class="flex items-start gap-2 rounded-md border-l-4 border-primary bg-info-bg p-3 text-sm text-text"
      data-testid="new-customer"
    >
      <svg
        class="mt-0.5 h-4 w-4 shrink-0 text-primary"
        viewBox="0 0 20 20"
        fill="currentColor"
        aria-hidden="true"
      >
        <path
          d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v1a1 1 0 1 1-2 0V7Zm0 4a1 1 0 1 1 2 0v3a1 1 0 1 1-2 0v-3Z"
        />
      </svg>
      <span class="min-w-0 break-words">{{
        t("chat.proposal.newCustomer", { name: quote.customer.name })
      }}</span>
    </p>

    <!-- Lo escribe el modelo y sale en el PDF: se ve antes de confirmar (S7-02). -->
    <p
      v-if="quote.subject"
      class="text-text [overflow-wrap:anywhere]"
      data-testid="proposal-subject"
    >
      {{ t("chat.proposal.subject", { subject: quote.subject }) }}
    </p>

    <AmountTable :rows="first" :caption="t('chat.proposal.lines')">
      <template #origin="{ row }">
        <PriceOrigin :source="sourceOf(row)" />
        <p v-if="isMaterial(row)" class="text-sm text-muted" data-testid="line-material">
          {{ t("chat.proposal.material") }}
        </p>
      </template>
    </AmountTable>
    <BaseDisclosure v-if="rest.length" :label="allLines">
      <AmountTable :rows="rest" :caption="t('chat.proposal.restLines')">
        <template #origin="{ row }">
          <PriceOrigin :source="sourceOf(row)" />
          <p v-if="isMaterial(row)" class="text-sm text-muted" data-testid="line-material">
            {{ t("chat.proposal.material") }}
          </p>
        </template>
      </AmountTable>
    </BaseDisclosure>

    <dl class="flex flex-col gap-1 text-text">
      <div class="flex items-baseline justify-between gap-3">
        <dt>{{ t("quotes.totals.base") }}</dt>
        <dd class="num">{{ formatMoney(quote.totals.base) }}</dd>
      </div>
      <div class="flex items-baseline justify-between gap-3">
        <dt>{{ t("quotes.totals.vatPending") }}</dt>
        <dd class="num text-muted">—</dd>
      </div>
      <div
        class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2 font-semibold"
      >
        <dt>{{ t("quotes.totals.totalNoVat") }}</dt>
        <dd class="num text-lg" data-testid="proposal-total">
          {{ formatMoney(quote.totals.base) }}
        </dd>
      </div>
    </dl>
    <p v-if="unpriced > 0" class="text-sm text-warning" data-testid="unpriced">
      {{ t("chat.proposal.unpriced", { count: unpriced }, unpriced) }}
    </p>
  </template>
</template>
