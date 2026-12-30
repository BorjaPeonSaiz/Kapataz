<script setup lang="ts">
// Hoja «Datos del cliente» (docs/08 §5, D3, CA-FA-05): nombre, NIF y domicilio. Dice qué no
// cambia. Con un NIF repetido no guarda nada ni da el nombre del otro cliente. Al abrirse desde
// «Completar», el foco va al campo que falta.
import { nextTick, onMounted, reactive, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import { failedState } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LoadState from "@/components/base/LoadState.vue";
import { useQuotesStore } from "@/stores/quotes";
import { getCustomer, updateCustomer, type Customer } from "./api";

export type CustomerField = "name" | "taxId" | "address";

const props = defineProps<{ customerId: string; focus?: CustomerField }>();
const emit = defineEmits<{ saved: [customer: Customer]; cancel: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();
const uid = useId();

const customer = ref<Customer | null>(null);
const state = ref<"loading" | "error" | "offline">("loading");
const form = reactive({ name: "", taxId: "", address: "" });
const saving = ref(false);
const failure = ref("");
const taxIdError = ref("");
const nameError = ref("");
const root = ref<HTMLElement | null>(null);

async function load() {
  state.value = "loading";
  const r = quotes.observe(await getCustomer(props.customerId));
  if (!r.ok) {
    state.value = failedState(r);
    return;
  }
  customer.value = r.data;
  form.name = r.data.name;
  form.taxId = r.data.tax_id ?? "";
  form.address = r.data.address ?? "";
  if (props.focus) {
    await nextTick();
    root.value?.querySelector<HTMLElement>(`[data-field="${props.focus}"] input`)?.focus();
  }
}
onMounted(load);

async function save() {
  const current = customer.value;
  if (!current || saving.value) return;
  failure.value = "";
  taxIdError.value = "";
  nameError.value = form.name.trim() ? "" : t("customerSheet.nameError");
  if (nameError.value) return;
  saving.value = true;
  const r = quotes.observe(
    await updateCustomer(current.id, {
      name: form.name.trim(),
      tax_id: form.taxId.trim() || null,
      address: form.address.trim() || null,
      lock_version: current.lock_version,
    }),
  );
  saving.value = false;
  if (r.ok) {
    emit("saved", r.data);
    return;
  }
  if (r.type === PROBLEM.customerTaxIdTaken) failure.value = t("customerSheet.duplicate");
  else if (r.type === PROBLEM.taxIdInvalid) taxIdError.value = t(problemMessageKey(r));
  else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t('customerSheet.title')"
    :confirm-label="t('customerSheet.save')"
    :cancel-label="t('customerSheet.cancel')"
    :loading="saving"
    :confirm-disabled="customer === null"
    @confirm="save"
    @cancel="emit('cancel')"
  >
    <div ref="root" class="flex flex-col gap-3">
      <p :id="`${uid}-keep`" class="text-sm text-text">{{ t("customerSheet.keep") }}</p>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
      <template v-if="customer">
        <BaseField
          v-model="form.name"
          data-field="name"
          :label="t('customerSheet.name')"
          autocomplete="off"
          :maxlength="120"
          :error="nameError"
        />
        <BaseField
          v-model="form.taxId"
          data-field="taxId"
          :label="t('customerSheet.taxId')"
          autocomplete="off"
          :maxlength="20"
          :error="taxIdError"
        />
        <BaseField
          v-model="form.address"
          data-field="address"
          :label="t('customerSheet.address')"
          autocomplete="off"
          :maxlength="250"
        />
      </template>
      <LoadState
        v-else
        :state="state"
        :loading="t('customerSheet.loading')"
        :error="t('customerSheet.loadError')"
        @retry="load"
      />
    </div>
  </ConfirmSheet>
</template>
