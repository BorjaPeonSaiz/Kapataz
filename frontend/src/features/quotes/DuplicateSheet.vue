<script setup lang="ts">
// «Duplicar presupuesto» (docs/07 §5.9): el cliente viene preseleccionado y se puede cambiar; es
// el único camino para cambiar de cliente (ADR-034). El agente no duplica.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { searchCustomers, type CustomerSummary } from "@/features/customers/api";
import { useQuotesStore } from "@/stores/quotes";
import { duplicateQuote, type Quote } from "./api";

const SEARCH_DELAY_MS = 250;

const props = defineProps<{ quote: Quote }>();
const emit = defineEmits<{ done: [copy: Quote]; cancel: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();

// `null` en cuanto se cambia el texto: el cliente de la copia es siempre uno elegido, nunca el
// anterior con otro nombre escrito encima.
const chosen = ref<{ id: string; name: string } | null>({
  id: props.quote.customer.id,
  name: props.quote.customer.name,
});
const text = ref(props.quote.customer.name);
const asked = ref(false);
const results = ref<CustomerSummary[]>([]);
const failure = ref("");
const busy = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let seq = 0;

async function search(q: string) {
  const mine = ++seq;
  const r = quotes.observe(await searchCustomers(q));
  if (mine === seq && r.ok) results.value = r.data.items;
}
watch(text, (value) => {
  if (value === chosen.value?.name) return;
  chosen.value = null;
  clearTimeout(timer);
  timer = setTimeout(() => void search(value.trim()), SEARCH_DELAY_MS);
});
onBeforeUnmount(() => clearTimeout(timer));
void search("");

const options = computed<ComboOption[]>(() =>
  results.value.map((c) => ({ id: c.id, label: c.name })),
);
const resultsLabel = computed(() =>
  t("quotes.create.customerResults", { count: options.value.length }, options.value.length),
);
const otherCustomer = computed(
  () => chosen.value !== null && chosen.value.id !== props.quote.customer.id,
);
const customerError = computed(() =>
  asked.value && !chosen.value ? t("quotes.duplicate.customerRequired") : undefined,
);

function onSelect(option: ComboOption) {
  chosen.value = { id: option.id, name: option.label };
  text.value = option.label;
}

async function confirm() {
  if (busy.value) return;
  asked.value = true;
  const customer = chosen.value;
  if (!customer) return;
  busy.value = true;
  failure.value = "";
  try {
    const r = quotes.observe(
      await duplicateQuote(props.quote.id, otherCustomer.value ? customer.id : undefined),
    );
    if (r.ok) emit("done", r.data);
    else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t('quotes.duplicate.title')"
    :body="t('quotes.duplicate.body')"
    :confirm-label="t('quotes.duplicate.confirm')"
    :cancel-label="t('quotes.duplicate.cancel')"
    :loading="busy"
    @confirm="confirm"
    @cancel="emit('cancel')"
  >
    <ComboBox
      v-model="text"
      :label="t('quotes.duplicate.customer')"
      :options="options"
      :results-label="resultsLabel"
      :error="customerError"
      :maxlength="200"
      @select="onSelect"
    />
    <p v-if="otherCustomer" class="mt-2 text-sm text-muted">
      {{ t("quotes.duplicate.otherCustomer") }}
    </p>
    <BaseAlert v-if="failure" class="mt-3" tone="danger" :title="failure" />
  </ConfirmSheet>
</template>
