<script setup lang="ts">
// Un borrador de factura tal como sale en una propuesta (docs/08 §12.1): descripción, líneas e
// importes del dominio, ya calculados (RN-02). La descripción acaba en la factura (asunto del PDF
// y del registro de alta), así que se ve antes de confirmar (S7-02, S8-01). Una rectificativa puede traer importes negativos: se leen
// «menos» (docs/08 §13).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import SignedAmount from "@/features/invoices/SignedAmount.vue";
import type { ProposedInvoiceDraft } from "./proposal";

const VISIBLE_LINES = 5;

const props = defineProps<{ draft: ProposedInvoiceDraft; totalLabel: string }>();
const { t } = useI18n();

type Row = AmountRow & { source: ProposedInvoiceDraft["lines"][number]["price_source"] };
const rows = computed<Row[]>(() =>
  props.draft.lines.map((l, i) => ({
    id: String(i),
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unit_price,
    discount: l.discount,
    amount: l.amount,
    source: l.price_source,
  })),
);
const first = computed(() => rows.value.slice(0, VISIBLE_LINES));
const rest = computed(() => rows.value.slice(VISIBLE_LINES));
const sourceOf = (row: AmountRow) => (row as Row).source;
const allLines = computed(() =>
  t("chat.proposal.moreLines", { count: rows.value.length }, rows.value.length),
);
</script>

<template>
  <div class="flex flex-col gap-3">
    <p
      v-if="draft.description"
      class="text-text [overflow-wrap:anywhere]"
      data-testid="proposal-description"
    >
      {{ t("chat.proposal.subject", { subject: draft.description }) }}
    </p>
    <AmountTable v-if="rows.length" :rows="first" :caption="t('chat.proposal.invoice.lines')">
      <template #origin="{ row }">
        <p
          v-if="sourceOf(row)"
          class="text-sm"
          :class="sourceOf(row) === 'none' ? 'text-warning' : 'text-muted'"
          data-testid="line-origin"
        >
          {{ t(`chat.proposal.invoice.origin.${sourceOf(row)}`) }}
        </p>
      </template>
    </AmountTable>
    <BaseDisclosure v-if="rest.length" :label="allLines">
      <AmountTable :rows="rest" :caption="t('chat.proposal.invoice.restLines')">
        <template #origin="{ row }">
          <p v-if="sourceOf(row)" class="text-sm text-muted" data-testid="line-origin">
            {{ t(`chat.proposal.invoice.origin.${sourceOf(row)}`) }}
          </p>
        </template>
      </AmountTable>
    </BaseDisclosure>

    <dl class="flex flex-col gap-1 text-text">
      <div class="flex items-baseline justify-between gap-3">
        <dt>{{ t("invoices.totals.base") }}</dt>
        <dd><SignedAmount :value="draft.base" /></dd>
      </div>
      <div class="flex items-baseline justify-between gap-3">
        <dt>{{ t("chat.proposal.invoice.tax") }}</dt>
        <dd><SignedAmount :value="draft.tax" /></dd>
      </div>
      <div
        class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2 font-semibold"
      >
        <dt>{{ totalLabel }}</dt>
        <dd class="text-lg" data-testid="proposal-total"><SignedAmount :value="draft.total" /></dd>
      </div>
    </dl>
  </div>
</template>
