<script setup lang="ts">
// Hoja «Pasar a «Enviado»» (docs/07 §6.2): qué pasa al compartir o descargar un borrador, con el
// resumen que calcula el servidor. El botón repite la acción para que no se pulse por inercia.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatDate, formatMoney } from "@/lib/format";
import type { QuoteSendSummary } from "./api";
import type { DeliveryMode } from "./usePdfDelivery";

const props = defineProps<{ summary: QuoteSendSummary; mode: DeliveryMode; loading?: boolean }>();
const emit = defineEmits<{ confirm: []; cancel: [] }>();
const { t } = useI18n();

const pending = computed(() => props.summary.vat_status === "pending" || !props.summary.total);
const rows = computed(() => [
  { label: t("quotes.send.customer"), value: props.summary.customer_name },
  {
    label: pending.value ? t("quotes.send.totalNoVat") : t("quotes.send.total"),
    value: formatMoney(pending.value ? props.summary.base : props.summary.total),
  },
  { label: t("quotes.send.validUntil"), value: formatDate(props.summary.valid_until) },
]);
</script>

<template>
  <ConfirmSheet
    :title="t('quotes.send.title')"
    :body="
      t(mode === 'share' ? 'quotes.send.intro' : 'quotes.send.introDownload', {
        number: summary.number,
      })
    "
    :confirm-label="t(mode === 'share' ? 'quotes.pdf.share' : 'quotes.pdf.download')"
    :cancel-label="t('quotes.send.cancel')"
    :loading="loading"
    @confirm="emit('confirm')"
    @cancel="emit('cancel')"
  >
    <!-- Sin «Mis datos» el PDF sale sin los datos del profesional: se avisa, no se impide. -->
    <BaseAlert
      v-if="!summary.has_issuer"
      tone="warning"
      quiet
      :title="t('quotes.send.noIssuer')"
      class="mb-3"
      data-testid="no-issuer"
    >
      <RouterLink
        :to="{ name: 'profile' }"
        class="focus-ring inline-flex min-h-11 items-center font-semibold text-text underline"
      >
        {{ t("quotes.send.goProfile") }}
      </RouterLink>
    </BaseAlert>
    <ul class="flex list-disc flex-col gap-1 pl-5">
      <li>{{ t("quotes.send.noEdit") }}</li>
      <li>{{ t("quotes.send.noMark") }}</li>
      <li>{{ t("quotes.send.byYou") }}</li>
      <li v-if="summary.demo">{{ t("quotes.send.demo") }}</li>
    </ul>
    <!-- minmax(0,1fr): con 1fr, un cliente largo sin espacios saca el total de la hoja (CA-PR-116). -->
    <dl class="mt-3 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1" data-testid="send-summary">
      <template v-for="row in rows" :key="row.label">
        <dt class="text-muted">{{ row.label }}</dt>
        <dd class="num break-words text-right font-semibold">{{ row.value }}</dd>
      </template>
    </dl>
  </ConfirmSheet>
</template>
