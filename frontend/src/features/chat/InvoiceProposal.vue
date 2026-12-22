<script setup lang="ts">
// Contenido de la tarjeta de `proponer_factura` (docs/08 §12.1, D5): cliente, presupuesto, fase,
// borradores con sus importes y avisos. Todo sale de la carga firmada; al confirmar solo se crea
// el borrador.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import { formatMoney } from "@/lib/format";
import ProposalDraft from "./ProposalDraft.vue";
import type { ProposedInvoice } from "./proposal";

const props = defineProps<{ invoice: ProposedInvoice }>();
const { t } = useI18n();

const count = computed(() => props.invoice.drafts.length);
const kind = computed(() =>
  props.invoice.phase
    ? t(`invoices.phase.${props.invoice.phase}`)
    : t("chat.proposal.invoice.loose"),
);
</script>

<template>
  <dl class="flex flex-col gap-1 text-text">
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.invoice.customer") }}</dt>
      <dd class="min-w-0 break-words" data-testid="proposal-customer">
        {{ invoice.customer.name }}
      </dd>
    </div>
    <div v-if="invoice.quote" class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.invoice.quote") }}</dt>
      <dd class="num">{{ invoice.quote.number ?? "—" }}</dd>
    </div>
    <div class="flex flex-wrap items-baseline gap-x-2">
      <dt class="text-muted">{{ t("chat.proposal.invoice.kind") }}</dt>
      <dd data-testid="proposal-phase">{{ kind }}</dd>
    </div>
  </dl>

  <p v-if="count > 1" class="text-sm text-text" data-testid="proposal-split">
    {{ t("chat.proposal.invoice.split") }}
  </p>

  <section
    v-for="(draft, i) in invoice.drafts"
    :key="i"
    class="flex flex-col gap-2"
    data-testid="proposal-draft"
  >
    <h4 v-if="count > 1" class="font-semibold text-text">
      {{ t("chat.proposal.invoice.draft", { n: i + 1, count }) }}
    </h4>
    <ProposalDraft :draft="draft" :total-label="t('invoices.totals.total')" />
  </section>

  <p v-if="!invoice.quote" class="text-sm text-muted" data-testid="proposal-vat-hint">
    {{ t("chat.proposal.invoice.vatHint") }}
  </p>

  <BaseAlert
    v-for="(w, i) in invoice.warnings"
    :key="`${w.code}-${i}`"
    tone="warning"
    quiet
    :title="
      t('invoices.warning.exceeds_pending', {
        pending: formatMoney(w.pending),
        excess: formatMoney(w.excess),
      })
    "
    :data-warning="w.code"
  />
</template>
