<script setup lang="ts">
// /facturas/:id (docs/08 §3.1): el editor si es un borrador y la ficha si está emitida. El borrador
// de una rectificativa tiene su propio editor, en el que solo se cambian el motivo y la descripción
// (§10.2). En solo lectura (RN-12) no se abre ningún editor. Un cobro o una anulación devuelven la
// factura al día.
import { computed, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { useQuotesStore } from "@/stores/quotes";
import CorrectiveEditor from "./CorrectiveEditor.vue";
import InvoiceDetail from "./InvoiceDetail.vue";
import InvoiceEditor from "./InvoiceEditor.vue";
import InvoiceStateAlerts from "./InvoiceStateAlerts.vue";
import { useLoadInvoice } from "./useLoadInvoice";

const { t } = useI18n();
const route = useRoute();
const store = useQuotesStore();
const { invoice, state, load } = useLoadInvoice();

const id = computed(() => String(route.params.id));
watch(id, (value) => void load(value), { immediate: true });

const editable = computed(() => invoice.value?.status === "draft" && !store.readOnly);
const editing = computed(() => editable.value && invoice.value?.kind === "invoice");
const correcting = computed(() => editable.value && invoice.value?.kind === "corrective");
watch(
  () => store.readOnly,
  (readOnly) => {
    if (readOnly && invoice.value?.status === "draft") void load(id.value);
  },
);
</script>

<template>
  <InvoiceStateAlerts
    v-if="state !== 'ready' || !invoice"
    :state="state === 'ready' ? 'loading' : state"
    :title="t('invoices.stateTitle.invoice')"
    @retry="load(id)"
  />
  <InvoiceEditor
    v-else-if="editing"
    :key="`${invoice.id}-edit`"
    :invoice="invoice"
    @refresh="load(id)"
  />
  <CorrectiveEditor
    v-else-if="correcting"
    :key="`${invoice.id}-correct-${invoice.lock_version}`"
    :invoice="invoice"
    @refresh="load(id)"
  />
  <InvoiceDetail
    v-else
    :key="`${invoice.id}-${invoice.status}`"
    :invoice="invoice"
    @updated="invoice = $event"
  />
</template>
