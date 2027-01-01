<script setup lang="ts">
// Alta en dos pasos (docs/07 §5.1): cliente y asunto, y solo al pulsar «Crear borrador» se
// asigna el número y existe el borrador. El cliente nuevo se crea con solo el nombre y no antes
// de ese momento, para no dejar clientes sueltos si la persona abandona.
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import SupportText from "@/components/base/SupportText.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { createCustomer, searchCustomers, type CustomerSummary } from "@/features/customers/api";
import { useTypedWork } from "@/lib/unsavedWork";
import { useQuotesStore } from "@/stores/quotes";
import { createQuote } from "./api";

const NEW_ID = "__new__";
const SEARCH_DELAY_MS = 250;
// El contrato exige los días de validez; hasta que haya ajustes (RF-CF-01) son 30.
const DEFAULT_VALIDITY_DAYS = 30;

const { t } = useI18n();
useTypedWork();
const router = useRouter();
const quotes = useQuotesStore();

const customerText = ref("");
const subject = ref("");
const results = ref<CustomerSummary[]>([]);
// Cliente existente elegido (o ya creado en un intento anterior).
const chosen = ref<{ id: string; name: string } | null>(null);
// Nombre de un cliente nuevo: se crea al pulsar «Crear borrador».
const pendingNew = ref<string | null>(null);
const customerError = ref("");
const formError = ref("");
const creating = ref(false);
const combo = ref<InstanceType<typeof ComboBox> | null>(null);
let timer: ReturnType<typeof setTimeout> | undefined;
let seq = 0;

watch(customerText, (text) => {
  // Escribir otra cosa deshace la elección anterior.
  if (chosen.value && text !== chosen.value.name) chosen.value = null;
  if (pendingNew.value !== null && text.trim() !== pendingNew.value) pendingNew.value = null;
  customerError.value = "";
  clearTimeout(timer);
  timer = setTimeout(() => void search(text.trim()), SEARCH_DELAY_MS);
});
onBeforeUnmount(() => clearTimeout(timer));
void search("");

async function search(q: string) {
  const mine = ++seq;
  const r = quotes.observe(await searchCustomers(q));
  if (mine === seq && r.ok) results.value = r.data.items;
}

const options = computed<ComboOption[]>(() => {
  const name = customerText.value.trim();
  const list: ComboOption[] = results.value.map((c) => ({ id: c.id, label: c.name }));
  const exact = results.value.some((c) => c.name.toLowerCase() === name.toLowerCase());
  if (name && !exact) {
    list.push({ id: NEW_ID, label: t("quotes.create.customerNewNamed", { name }) });
  }
  return list;
});
const resultsLabel = computed(() =>
  t("quotes.create.customerResults", { count: options.value.length }, options.value.length),
);

function onSelect(option: ComboOption) {
  customerError.value = "";
  if (option.id === NEW_ID) {
    pendingNew.value = customerText.value.trim();
    chosen.value = null;
    return;
  }
  chosen.value = { id: option.id, name: option.label };
  pendingNew.value = null;
  customerText.value = option.label;
}

const hasCustomer = computed(() => chosen.value !== null || pendingNew.value !== null);

async function submit() {
  if (creating.value) return;
  formError.value = "";
  if (!hasCustomer.value) {
    customerError.value = t("quotes.create.customerRequired");
    await nextTick();
    combo.value?.focus();
    return;
  }
  creating.value = true;
  try {
    if (!chosen.value && pendingNew.value !== null) {
      const c = quotes.observe(await createCustomer({ name: pendingNew.value }));
      if (!c.ok) {
        customerError.value = t(problemMessageKey(c));
        return;
      }
      // Si el alta del presupuesto falla, un reintento reutiliza este cliente.
      chosen.value = { id: c.data.id, name: c.data.name };
      pendingNew.value = null;
    }
    const customer = chosen.value;
    if (!customer) return;
    const r = quotes.observe(
      await createQuote({
        customer_id: customer.id,
        subject: subject.value.trim() || null,
        validity_days: DEFAULT_VALIDITY_DAYS,
      }),
    );
    if (r.ok) {
      await router.push({ name: "quote", params: { id: r.data.id } });
    } else {
      formError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    }
  } finally {
    creating.value = false;
  }
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-xl flex-col gap-4 p-4">
    <h1 class="font-display text-2xl text-text">{{ t("quotes.create.title") }}</h1>

    <BaseAlert v-if="quotes.readOnly" tone="info" :title="t('quotes.readOnly')" quiet />
    <BaseAlert v-if="formError" tone="danger" :title="t('quotes.create.error')">
      <SupportText :text="formError" />
    </BaseAlert>

    <form class="flex flex-col gap-4" novalidate @submit.prevent="submit">
      <ComboBox
        ref="combo"
        v-model="customerText"
        :label="t('quotes.create.customer')"
        :options="options"
        :results-label="resultsLabel"
        :hint="t('quotes.create.customerHelp')"
        :error="customerError"
        :maxlength="200"
        @select="onSelect"
      />
      <p v-if="chosen" class="text-sm text-text" role="status">
        {{ t("quotes.create.customerChosen", { name: chosen.name }) }}
      </p>
      <p v-else-if="pendingNew !== null" class="text-sm text-text" role="status">
        {{ t("quotes.create.customerNewNamed", { name: pendingNew }) }}
      </p>

      <BaseField
        v-model="subject"
        :label="t('quotes.create.subject')"
        :placeholder="t('quotes.create.subjectPlaceholder')"
        :maxlength="200"
        autocomplete="off"
      />

      <div class="flex flex-col gap-2">
        <BaseButton write type="submit" size="lg" :loading="creating" block>
          {{ t("quotes.create.submit") }}
        </BaseButton>
        <p class="text-sm text-muted">{{ t("quotes.create.hint") }}</p>
        <LinkButton :to="{ name: 'quotes' }" variant="ghost">{{
          t("quotes.create.cancel")
        }}</LinkButton>
      </div>
    </form>
  </main>
</template>
