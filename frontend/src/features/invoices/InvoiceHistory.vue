<script setup lang="ts">
// Historial de la factura (docs/08 §10.4, RF-FA-08, CA-FA-43), plegado. Se pide al abrirlo. Una
// línea por evento, del más reciente al más antiguo, con los de las facturas que comparten su
// saldo: «16/12/2026, 10:42 · Cobro apuntado con el asistente». El actor solo se dice si no es el
// usuario desde el formulario.
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { formatDate, formatTime } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { getInvoiceHistory, type InvoiceEvent } from "./api";

const props = defineProps<{
  invoiceId: string;
  /** Cambia con cada cobro, devolución o anulación de la ficha (R8-F-13). */
  revision?: number;
}>();
const { t } = useI18n();
const quotes = useQuotesStore();

const open = ref(false);
const state = ref<"idle" | "loading" | "ready" | "error">("idle");
const items = ref<InvoiceEvent[]>([]);

async function load() {
  state.value = "loading";
  const r = quotes.observe(await getInvoiceHistory(props.invoiceId));
  if (!r.ok) {
    state.value = "error";
    return;
  }
  items.value = r.data.items;
  state.value = "ready";
}

// Se vuelve a pedir cada vez que se abre: puede haber un cobro nuevo.
watch(open, (isOpen) => {
  if (isOpen) void load();
});
// Abierto mientras se apunta un movimiento: se pone al día sin cerrarlo.
watch(
  () => props.revision,
  () => {
    if (open.value) void load();
  },
);

function describe(e: InvoiceEvent): string {
  const event = t(`invoices.history.event.${e.event_type}`);
  const parts = [e.actor === "user" ? event : `${event} ${t(`invoices.history.by.${e.actor}`)}`];
  if (e.invoice) parts.push(e.invoice.number);
  if (e.phase && e.phase !== "full") parts.push(t(`invoices.phase.${e.phase}`));
  if (e.correction_type) parts.push(t(`invoices.history.correction.${e.correction_type}`));
  if (e.method) parts.push(t(`invoices.detail.method.${e.method}`));
  return parts.join(" · ");
}
</script>

<template>
  <BaseDisclosure v-model="open" :label="t('invoices.history.title')">
    <p v-if="state === 'loading'" role="status" class="text-muted">
      {{ t("invoices.history.loading") }}
    </p>
    <div v-else-if="state === 'error'" class="flex flex-col items-start gap-2">
      <p class="text-text">{{ t("invoices.history.error") }}</p>
      <BaseButton variant="secondary" @click="load">{{ t("invoices.history.retry") }}</BaseButton>
    </div>
    <p v-else-if="!items.length" class="text-muted">{{ t("invoices.history.empty") }}</p>
    <ol v-else class="flex flex-col gap-1" data-testid="history">
      <li v-for="(e, i) in items" :key="i" class="num text-text">
        {{ formatDate(e.occurred_at) }}, {{ formatTime(e.occurred_at) }} · {{ describe(e) }}
      </li>
    </ol>
  </BaseDisclosure>
</template>
