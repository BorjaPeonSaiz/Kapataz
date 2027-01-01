<script setup lang="ts">
// Alta de una factura suelta (docs/08 §8.1): cliente y descripción. «Crear borrador» lleva al
// editor y no gasta número. El cliente nuevo se crea con solo el nombre y no antes de ese momento,
// para no dejar clientes sueltos si la persona abandona (como en docs/07 §5.1).
import { nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import SupportText from "@/components/base/SupportText.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ComboBox from "@/components/base/ComboBox.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { useCustomerChoice } from "@/features/customers/useCustomerChoice";
import { useTypedWork } from "@/lib/unsavedWork";
import { useQuotesStore } from "@/stores/quotes";
import { createInvoice } from "./api";

const { t } = useI18n();
useTypedWork();
const router = useRouter();
const quotes = useQuotesStore();
const customer = useCustomerChoice();
const { text: customerText, chosen, pendingNew, error: customerError } = customer;

const description = ref("");
const formError = ref("");
const creating = ref(false);
const combo = ref<InstanceType<typeof ComboBox> | null>(null);

async function submit() {
  if (creating.value) return;
  formError.value = "";
  creating.value = true;
  try {
    const picked = await customer.resolve();
    if (!picked) {
      await nextTick();
      combo.value?.focus();
      return;
    }
    const r = quotes.observe(
      await createInvoice({
        customer_id: picked.id,
        description: description.value.trim() || null,
      }),
    );
    if (r.ok) {
      await router.push({ name: "invoice", params: { id: r.data.id } });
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
    <h1 class="font-display text-2xl text-text">{{ t("invoices.create.title") }}</h1>

    <BaseAlert v-if="quotes.readOnly" tone="info" :title="t('invoices.readOnly')" quiet />
    <BaseAlert v-if="formError" tone="danger" :title="t('invoices.create.error')">
      <SupportText :text="formError" />
    </BaseAlert>

    <form class="flex flex-col gap-4" novalidate @submit.prevent="submit">
      <ComboBox
        ref="combo"
        v-model="customerText"
        :label="t('invoices.create.customer')"
        :options="customer.options.value"
        :results-label="customer.resultsLabel.value"
        :hint="t('invoices.create.customerHelp')"
        :error="customerError"
        :maxlength="200"
        @select="customer.select"
      />
      <p v-if="chosen" class="text-sm text-text" role="status">
        {{ t("invoices.create.customerChosen", { name: chosen.name }) }}
      </p>
      <p v-else-if="pendingNew !== null" class="text-sm text-text" role="status">
        {{ t("invoices.create.customerNewNamed", { name: pendingNew }) }}
      </p>

      <BaseField
        v-model="description"
        :label="t('invoices.create.description')"
        :hint="t('invoices.create.descriptionHelp')"
        :maxlength="500"
        autocomplete="off"
      />

      <div class="flex flex-col gap-2">
        <BaseButton write type="submit" size="lg" :loading="creating" block>
          {{ t("invoices.create.submit") }}
        </BaseButton>
        <p class="text-sm text-muted">{{ t("invoices.create.hint") }}</p>
        <LinkButton :to="{ name: 'invoices' }" variant="ghost">{{
          t("invoices.create.cancel")
        }}</LinkButton>
      </div>
    </form>
  </main>
</template>
