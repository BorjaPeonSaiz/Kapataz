<script setup lang="ts">
// Hoja «Corregir datos» del proveedor (docs/11 §6.3), como la del cliente (CustomerSheet.vue). El
// NIF puede ser extranjero. Dice qué no cambia: los documentos conservan lo impreso.
import { reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import { updateSupplier, type SupplierDetail } from "./api";

const props = defineProps<{ supplier: SupplierDetail }>();
const emit = defineEmits<{ saved: [supplier: SupplierDetail]; stale: []; cancel: [] }>();
const { t } = useI18n();
const store = useQuotesStore();

const form = reactive({
  name: props.supplier.name,
  taxId: props.supplier.tax_id ?? "",
  address: props.supplier.address ?? "",
});
const saving = ref(false);
const failure = ref("");
const nameError = ref("");
const taxIdError = ref("");

async function save() {
  if (saving.value) return;
  failure.value = "";
  taxIdError.value = "";
  nameError.value = form.name.trim() ? "" : t("suppliers.edit.nameError");
  if (nameError.value) return;
  saving.value = true;
  const r = store.observe(
    await updateSupplier(props.supplier.id, {
      name: form.name.trim(),
      tax_id: form.taxId.trim() || null,
      address: form.address.trim() || null,
      lock_version: props.supplier.lock_version,
    }),
  );
  saving.value = false;
  if (r.ok) emit("saved", r.data);
  else if (r.type === PROBLEM.taxIdInvalid) taxIdError.value = t("suppliers.edit.taxIdError");
  else if (r.type === PROBLEM.supplierTaxIdTaken) failure.value = t("suppliers.edit.duplicate");
  // La ficha de detrás es antigua: se cierra para cargar la última.
  else if (r.type === PROBLEM.dataModified) emit("stale");
  else if (r.status === 404) failure.value = t("suppliers.notFound");
  else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t('suppliers.edit.title')"
    :confirm-label="t('suppliers.edit.save')"
    :cancel-label="t('suppliers.cancel')"
    :loading="saving"
    @confirm="save"
    @cancel="emit('cancel')"
  >
    <div class="flex flex-col gap-3">
      <p class="text-sm text-text">{{ t("suppliers.edit.keep") }}</p>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
      <BaseField
        v-model="form.name"
        :label="t('suppliers.name')"
        autocomplete="off"
        :maxlength="120"
        :error="nameError"
      />
      <BaseField
        v-model="form.taxId"
        :label="t('suppliers.taxId')"
        :hint="t('suppliers.edit.taxIdHint')"
        autocomplete="off"
        :maxlength="30"
        :error="taxIdError"
      />
      <BaseField
        v-model="form.address"
        :label="t('suppliers.address')"
        autocomplete="off"
        :maxlength="250"
      />
    </div>
  </ConfirmSheet>
</template>
