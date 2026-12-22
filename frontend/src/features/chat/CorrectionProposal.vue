<script setup lang="ts">
// Contenido de la tarjeta de `proponer_rectificativa` (docs/08 §12.1, D5): factura, motivo,
// cambios línea a línea, importes y qué pasará con el saldo (ADR-037). Todo sale de la carga
// firmada; al confirmar solo se crea el borrador.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatMoney, formatQuantity } from "@/lib/format";
import ProposalDraft from "./ProposalDraft.vue";
import type { ProposedCorrection } from "./proposal";

const props = defineProps<{ correction: ProposedCorrection }>();
const { t } = useI18n();

const amount = (quantity: string, price: string) =>
  `${formatQuantity(quantity)} × ${formatMoney(price)}`;
const changes = computed(() =>
  props.correction.changes.map((c) => {
    const before = amount(c.quantity_before, c.unit_price_before);
    return c.quantity_after === null
      ? t("chat.proposal.correction.notDone", { description: c.description, before })
      : t("chat.proposal.correction.change", {
          description: c.description,
          before,
          after: amount(c.quantity_after, c.unit_price_after),
        });
  }),
);
// Sin cambios de líneas: un anticipo cambia lo cobrado (S8-02); si no, o se anula entera o solo
// cambian los datos (ProposedCorrectionOut).
const noChanges = computed(() => {
  const { advance, cause } = props.correction;
  if (advance) {
    return t("chat.proposal.correction.advance", {
      invoiced: formatMoney(advance.invoiced),
      collected: formatMoney(advance.collected),
    });
  }
  return cause === "not_due"
    ? t("chat.proposal.correction.whole")
    : t("chat.proposal.correction.wrongData");
});
const balance = computed(() => {
  const b = props.correction.balance_after;
  if (b.status === "refund_due") {
    return t("invoices.issue.afterRefund", { amount: formatMoney(b.refundable) });
  }
  if (b.status === "pending" || b.status === "partially_paid") {
    return t("invoices.issue.afterPending", { amount: formatMoney(b.pending) });
  }
  return t("invoices.issue.afterNothing");
});
</script>

<template>
  <dl class="flex flex-col gap-1 text-text">
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.correction.invoice") }}</dt>
      <dd class="num">{{ correction.invoice.number ?? "—" }}</dd>
    </div>
    <div v-if="correction.customer_name" class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.invoice.customer") }}</dt>
      <dd class="min-w-0 break-words">{{ correction.customer_name }}</dd>
    </div>
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.correction.cause") }}</dt>
      <dd data-testid="proposal-cause">{{ t(`invoices.correct.cause.${correction.cause}`) }}</dd>
    </div>
  </dl>

  <!-- Sale en la factura: se ve antes de confirmar, como el asunto de un presupuesto (S7-02). -->
  <p
    v-if="correction.reason"
    class="text-text [overflow-wrap:anywhere]"
    data-testid="proposal-reason"
  >
    {{ t("chat.proposal.correction.reason", { reason: correction.reason }) }}
  </p>

  <section class="flex flex-col gap-1">
    <h4 class="font-semibold text-text">{{ t("chat.proposal.correction.changes") }}</h4>
    <ul v-if="changes.length" class="flex flex-col gap-1 text-text" data-testid="proposal-changes">
      <li v-for="(c, i) in changes" :key="i" class="num [overflow-wrap:anywhere]">{{ c }}</li>
    </ul>
    <p v-else class="text-text" data-testid="proposal-changes">{{ noChanges }}</p>
  </section>

  <ProposalDraft
    :draft="correction.draft"
    :total-label="
      correction.correction_type === 'difference'
        ? t('chat.proposal.correction.difference')
        : t('chat.proposal.correction.substitution')
    "
  />

  <p class="font-semibold text-text" data-testid="proposal-balance">{{ balance }}</p>
</template>
