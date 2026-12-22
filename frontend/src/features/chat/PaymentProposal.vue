<script setup lang="ts">
// Contenido de la tarjeta de `proponer_cobro` (docs/08 §12.1, D5): factura, cliente, importe,
// fecha, forma y lo que quedará pendiente, con el aviso de efectivo o Bizum (RN-F-13). Todo sale
// de la carga firmada; al confirmar, el cobro queda apuntado.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import { formatDate, formatMoney } from "@/lib/format";
import type { ProposedPayment } from "./proposal";

const props = defineProps<{ payment: ProposedPayment }>();
const { t } = useI18n();

// El signo lo da el servidor; quitarlo no es calcular (RN-02).
const after = computed(() => {
  const pending = props.payment.pending_after.trim();
  if (pending.startsWith("-")) {
    return t("invoices.issue.afterRefund", { amount: formatMoney(pending.slice(1)) });
  }
  if (/^0+(\.0+)?$/.test(pending)) return t("chat.proposal.payment.paid");
  return t("invoices.issue.afterPending", { amount: formatMoney(pending) });
});
const warning = computed(() => {
  const m = props.payment.method;
  if (!props.payment.method_warning || (m !== "cash" && m !== "bizum")) return "";
  return t(`invoices.payment.warn.${m}`);
});
</script>

<template>
  <dl class="flex flex-col gap-1 text-text">
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.payment.invoice") }}</dt>
      <dd class="num">{{ payment.invoice.number ?? "—" }}</dd>
    </div>
    <div v-if="payment.customer_name" class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.invoice.customer") }}</dt>
      <dd class="min-w-0 break-words">{{ payment.customer_name }}</dd>
    </div>
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.payment.amount") }}</dt>
      <dd class="num font-semibold" data-testid="proposal-amount">
        {{ formatMoney(payment.amount) }}
      </dd>
    </div>
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.payment.date") }}</dt>
      <dd class="num">{{ formatDate(payment.paid_at) }}</dd>
    </div>
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.payment.method") }}</dt>
      <dd>{{ t(`invoices.detail.method.${payment.method}`) }}</dd>
    </div>
  </dl>

  <p class="font-semibold text-text" data-testid="proposal-balance">{{ after }}</p>

  <BaseAlert v-if="warning" tone="warning" quiet :title="warning" data-warning="method" />
</template>
