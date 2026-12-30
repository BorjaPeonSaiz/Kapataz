<script setup lang="ts">
// «Cambiar de cliente» en el borrador de una factura suelta (docs/08 §8.2). El de un presupuesto
// no se cambia. Se elige uno existente o se crea con el nombre, como en el alta (§8.1).
import { nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import ComboBox from "@/components/base/ComboBox.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useCustomerChoice, type ChosenCustomer } from "@/features/customers/useCustomerChoice";

const emit = defineEmits<{ chosen: [customer: ChosenCustomer]; cancel: [] }>();
const { t } = useI18n();
const customer = useCustomerChoice();
const { text, chosen, pendingNew, error } = customer;
const busy = ref(false);
const combo = ref<InstanceType<typeof ComboBox> | null>(null);

async function confirm() {
  if (busy.value) return;
  busy.value = true;
  const picked = await customer.resolve();
  busy.value = false;
  if (picked) {
    emit("chosen", picked);
    return;
  }
  await nextTick();
  combo.value?.focus();
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t('invoices.editor.customerChange')"
    :confirm-label="t('invoices.editor.customerChange')"
    :cancel-label="t('invoices.editor.customerChangeCancel')"
    :loading="busy"
    @confirm="confirm"
    @cancel="emit('cancel')"
  >
    <div class="flex flex-col gap-2">
      <ComboBox
        ref="combo"
        v-model="text"
        :label="t('invoices.create.customer')"
        :options="customer.options.value"
        :results-label="customer.resultsLabel.value"
        :hint="t('invoices.create.customerHelp')"
        :error="error"
        :maxlength="200"
        @select="customer.select"
      />
      <p v-if="chosen" class="text-sm text-text" role="status">
        {{ t("invoices.create.customerChosen", { name: chosen.name }) }}
      </p>
      <p v-else-if="pendingNew !== null" class="text-sm text-text" role="status">
        {{ t("invoices.create.customerNewNamed", { name: pendingNew }) }}
      </p>
    </div>
  </ConfirmSheet>
</template>
