<script setup lang="ts">
// /facturas/:id (docs/08 §3.1): el editor si es un borrador y la ficha si está emitida. En solo
// lectura (RN-12) el editor no se abre. El borrador de una rectificativa se ve en la ficha hasta
// que tenga su pantalla (fase 2.7b). Un cobro o una anulación devuelven la factura al día.
import { computed, watch } from "vue";
import { useRoute } from "vue-router";
import { useQuotesStore } from "@/stores/quotes";
import InvoiceDetail from "./InvoiceDetail.vue";
import InvoiceEditor from "./InvoiceEditor.vue";
import InvoiceStateAlerts from "./InvoiceStateAlerts.vue";
import { useLoadInvoice } from "./useLoadInvoice";

const route = useRoute();
const store = useQuotesStore();
const { invoice, state, load } = useLoadInvoice();

const id = computed(() => String(route.params.id));
watch(id, (value) => void load(value), { immediate: true });

const editing = computed(
  () => invoice.value?.status === "draft" && invoice.value.kind === "invoice" && !store.readOnly,
);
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
    @retry="load(id)"
  />
  <InvoiceEditor
    v-else-if="editing"
    :key="`${invoice.id}-edit`"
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
