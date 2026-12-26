<script setup lang="ts">
// Avisos de las fases de una obra en el borrador (docs/08 §8.3): el otro borrador que tiene
// (CA-FA-32) y, en la final, si lo facturado ya llega o pasa de lo hecho (CA-FA-31).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import { formatMoney } from "@/lib/format";
import type { Invoice, QuoteBilling } from "./api";

const props = defineProps<{
  invoice: Pick<Invoice, "final" | "totals">;
  siblings: QuoteBilling["invoices"];
}>();
const { t } = useI18n();

const outcome = computed(() => props.invoice.final?.outcome ?? null);
// Lo facturado de más: la base negativa de la final, sin el signo (no es un cálculo).
const overbilledBy = computed(() => formatMoney(props.invoice.totals.base.replace(/^-/, "")));
const corrections = computed(() =>
  (props.invoice.final?.corrections ?? []).flatMap((c) => c.invoices),
);
</script>

<template>
  <BaseAlert
    v-if="siblings.length"
    tone="info"
    :title="t('invoices.editor.siblings', siblings.length)"
    data-testid="siblings"
  >
    <template #actions>
      <LinkButton
        v-for="s in siblings"
        :key="s.id"
        variant="secondary"
        :to="{ name: 'invoice', params: { id: s.id } }"
      >
        {{
          s.kind === "corrective"
            ? t("invoices.editor.siblingCorrective")
            : t("invoices.editor.siblingPhase", {
                phase: t(`invoices.phase.${s.phase ?? "full"}`),
              })
        }}
      </LinkButton>
    </template>
  </BaseAlert>
  <BaseAlert
    v-if="outcome === 'overbilled'"
    tone="warning"
    :title="t('invoices.editor.final.overbilled', { amount: overbilledBy })"
    data-testid="final-overbilled"
  >
    <p v-if="corrections.length">{{ t("invoices.editor.final.corrections") }}</p>
    <ul v-if="corrections.length" class="mt-1 flex flex-col gap-1">
      <li v-for="c in corrections" :key="c.invoice_id" class="flex justify-between gap-3">
        <span class="num">{{ c.number }}</span>
        <SignedAmount :value="c.base" />
      </li>
    </ul>
  </BaseAlert>
  <BaseAlert
    v-if="outcome === 'settled'"
    tone="info"
    :title="t('invoices.editor.final.settled')"
    data-testid="final-settled"
  >
    {{ t("invoices.editor.final.settledHelp") }}
  </BaseAlert>
</template>
