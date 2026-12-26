<script setup lang="ts">
// Una compra en el listado (docs/10 §8): un único enlace a la revisión de su documento, con el
// original. Un abono lleva su importe en negativo y lo dice con texto.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseBadge from "@/components/base/BaseBadge.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import { formatDate } from "@/lib/format";
import type { Purchase } from "./api";

const props = defineProps<{ purchase: Purchase }>();
const { t } = useI18n();

const what = computed(() =>
  [t(`purchases.kind.${props.purchase.kind}`), props.purchase.number].filter(Boolean).join(" "),
);
</script>

<template>
  <RouterLink
    :to="{
      name: 'document-review',
      params: { id: purchase.document_id },
      query: { desde: 'compras' },
    }"
    class="focus-ring flex min-h-14 flex-col gap-1 rounded-md border border-border bg-surface p-3 no-underline sm:flex-row sm:items-center sm:justify-between sm:gap-4"
    data-testid="purchase-card"
  >
    <span class="flex min-w-0 flex-col">
      <span class="break-words font-semibold text-text">{{ purchase.supplier.name }}</span>
      <span class="break-words text-sm text-text">
        {{ what }} · <span class="num">{{ formatDate(purchase.issue_date) }}</span>
      </span>
    </span>
    <span class="flex shrink-0 items-center gap-2">
      <BaseBadge v-if="purchase.is_credit_note" tone="neutral" icon="return">
        {{ t("purchases.creditNote") }}
      </BaseBadge>
      <SignedAmount
        v-if="purchase.printed_total !== null"
        :value="purchase.printed_total"
        class="text-lg font-bold text-text"
      />
      <span v-else class="text-sm text-muted">{{ t("purchases.noAmount") }}</span>
    </span>
  </RouterLink>
</template>
