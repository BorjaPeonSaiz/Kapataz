<script setup lang="ts">
// Tarjeta de una factura en el listado (docs/08 §7): un único enlace de 56 px como mínimo.
// Borrador: borde discontinuo sobre `surface`, «Borrador de factura» y sin número (CA-FA-13).
// Emitida: borde continuo, candado con texto accesible y fondo `issued-bg` (CA-FA-14). Lo pendiente
// solo sale en la factura que lleva el saldo; las demás dicen con cuál lo comparten (CA-FA-12).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { formatDate, formatMoney } from "@/lib/format";
import type { InvoiceSummary } from "./api";
import InvoiceChips from "./InvoiceChips.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";

const props = defineProps<{ invoice: InvoiceSummary }>();
const { t } = useI18n();

const isDraft = computed(() => props.invoice.status === "draft");
const phase = computed(() =>
  props.invoice.phase && props.invoice.phase !== "full"
    ? t(`invoices.phase.${props.invoice.phase}`)
    : "",
);
const balanceText = computed(() => {
  const inv = props.invoice;
  if (inv.status === "draft" || inv.substituted_by) return "";
  if (!inv.balance) {
    return inv.balance_with ? t("invoices.balance.with", { number: inv.balance_with.number }) : "";
  }
  switch (inv.balance.status) {
    case "pending":
    case "partially_paid":
      return t("invoices.balance.pending", { amount: formatMoney(inv.balance.pending) });
    case "refund_due":
      return t("invoices.balance.refund", { amount: formatMoney(inv.balance.refundable) });
    default:
      return "";
  }
});
</script>

<template>
  <RouterLink
    :to="{ name: 'invoice', params: { id: invoice.id } }"
    class="focus-ring flex min-h-14 flex-col gap-2 rounded-md p-3 no-underline lg:grid lg:grid-cols-[12rem_1fr_8rem_9rem_9rem] lg:items-center lg:gap-4"
    :class="
      isDraft
        ? 'border-2 border-dashed border-draft bg-surface'
        : 'border-2 border-solid border-issued bg-issued-bg'
    "
    data-testid="invoice-card"
    :data-draft="isDraft || undefined"
  >
    <span class="flex flex-wrap items-center justify-between gap-2 lg:flex-col lg:items-start">
      <span v-if="isDraft" class="font-semibold text-text">{{ t("invoices.draftTitle") }}</span>
      <span v-else class="num inline-flex items-center gap-1 font-semibold text-text">
        <svg
          class="h-4 w-4 shrink-0"
          viewBox="0 0 20 20"
          fill="currentColor"
          aria-hidden="true"
          data-testid="lock"
        >
          <path
            fill-rule="evenodd"
            d="M10 2a4 4 0 0 0-4 4v2H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-1V6a4 4 0 0 0-4-4Zm2 6V6a2 2 0 1 0-4 0v2h4Z"
          />
        </svg>
        <span class="sr-only">{{ t("invoices.issuedSr") }}: </span>{{ invoice.number }}
      </span>
      <InvoiceChips :invoice="invoice" />
    </span>
    <span class="flex min-w-0 flex-col">
      <span class="break-words font-semibold text-text">
        {{ invoice.customer.name }}<template v-if="phase"> · {{ phase }}</template>
      </span>
      <span v-if="invoice.description" class="line-clamp-2 break-words text-text">
        {{ invoice.description }}
      </span>
    </span>
    <span class="num text-sm text-text">{{ formatDate(invoice.issue_date) }}</span>
    <span class="num text-sm text-text">
      <template v-if="invoice.due_date">
        {{ t("invoices.list.dueOn", { date: formatDate(invoice.due_date) }) }}
      </template>
    </span>
    <span class="flex flex-col items-end gap-1 text-right">
      <span class="num text-lg font-bold text-text">
        <template v-if="invoice.total === null">{{ t("invoices.list.noAmount") }}</template>
        <SignedAmount v-else :value="invoice.total" />
      </span>
      <span v-if="balanceText" class="num text-sm font-semibold text-text">{{ balanceText }}</span>
    </span>
  </RouterLink>
</template>
