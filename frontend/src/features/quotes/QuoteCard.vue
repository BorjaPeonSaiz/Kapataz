<script setup lang="ts">
// Tarjeta de un presupuesto en el listado (docs/07 §4): un único enlace de 56 px como mínimo.
// Un borrador lleva borde discontinuo sobre `surface` (nunca texto `primary` sobre `draft-bg`).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { formatDate, formatMoney } from "@/lib/format";
import type { QuoteSummary } from "./api";
import QuoteStatusBadge from "./QuoteStatusBadge.vue";

const props = defineProps<{ quote: QuoteSummary }>();
const { t } = useI18n();

const isDraft = computed(() => props.quote.status === "draft");
const date = computed(() => formatDate(props.quote.sent_at ?? props.quote.created_at));
const validUntil = computed(() => formatDate(props.quote.valid_until));
// Sin destinatario no hay IVA: se enseña la base como «sin IVA», nunca como total.
const amount = computed(() =>
  props.quote.vat_status === "pending" || props.quote.total === null
    ? t("quotes.list.withoutVat", { amount: formatMoney(props.quote.base) })
    : formatMoney(props.quote.total),
);
</script>

<template>
  <RouterLink
    :to="{ name: 'quote', params: { id: quote.id } }"
    class="focus-ring flex min-h-14 flex-col gap-2 rounded-md bg-surface p-3 no-underline lg:grid lg:grid-cols-[11rem_1fr_9rem_10rem] lg:items-center lg:gap-4"
    :class="isDraft ? 'border-2 border-dashed border-draft' : 'border border-border-strong'"
    data-testid="quote-card"
    :data-draft="isDraft || undefined"
  >
    <span class="flex items-center justify-between gap-2 lg:flex-col lg:items-start">
      <span class="num font-semibold text-text">{{ quote.number }}</span>
      <QuoteStatusBadge :state="quote.status" />
    </span>
    <span class="flex min-w-0 flex-col">
      <span class="break-words font-semibold text-text">{{ quote.customer.name }}</span>
      <span v-if="quote.subject || quote.version > 1" class="break-words text-text">
        {{ quote.subject }}
        <template v-if="quote.version > 1">
          <template v-if="quote.subject"> · </template
          >{{ t("quotes.version", { n: quote.version }) }}
        </template>
      </span>
    </span>
    <span class="flex flex-col gap-1 text-sm text-muted">
      <span class="num">{{ date }}</span>
      <span v-if="validUntil" class="num">
        {{ t("quotes.list.validUntil", { date: validUntil }) }}
      </span>
      <span v-if="quote.unpriced_lines > 0" class="flex items-center gap-1 text-warning">
        <svg class="h-4 w-4 shrink-0" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
          <path
            d="M8.3 3.2a2 2 0 0 1 3.4 0l5.5 9.6A2 2 0 0 1 15.5 16h-11a2 2 0 0 1-1.7-3.2l5.5-9.6ZM10 7a1 1 0 0 0-1 1v3a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1Zm0 7.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
          />
        </svg>
        {{ t("quotes.list.unpriced", { count: quote.unpriced_lines }, quote.unpriced_lines) }}
      </span>
      <span v-if="quote.has_unsent_version" class="text-text">
        {{ t("quotes.list.newVersionPending") }}
      </span>
    </span>
    <span class="num text-right text-lg font-bold text-text">{{ amount }}</span>
  </RouterLink>
</template>
