<script setup lang="ts">
// Bloque «Cliente» (RF-IN-08, docs/05 §5.5). Nunca se fusiona sin que la persona lo elija.
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import type { CustomerCandidates } from "./api";

defineProps<{ candidates: CustomerCandidates | null; refreshed?: boolean; readonly?: boolean }>();
/** Id del cliente elegido; cadena vacía = cliente nuevo. */
const choice = defineModel<string>({ default: "" });

const { t } = useI18n();
</script>

<template>
  <div v-if="candidates && !readonly" class="flex flex-col gap-2">
    <p v-if="refreshed" role="status" class="text-sm text-muted">
      {{ t("documents.customer.refreshed") }}
    </p>
    <BaseAlert
      v-if="candidates.same_tax_id"
      tone="success"
      :title="t('documents.customer.title')"
      quiet
    >
      {{
        t("documents.customer.existing", {
          name: candidates.same_tax_id.name,
          taxId: candidates.same_tax_id.tax_id ?? t("documents.customer.noTaxId"),
        })
      }}
    </BaseAlert>
    <fieldset v-else-if="candidates.similar.length" class="flex flex-col gap-2">
      <legend class="mb-1 text-text">{{ t("documents.customer.pick") }}</legend>
      <label
        v-for="c in candidates.similar"
        :key="c.id"
        class="flex min-h-14 items-start gap-3 rounded-md border border-border bg-surface p-3"
      >
        <input v-model="choice" type="radio" name="customer" :value="c.id" class="mt-1 h-5 w-5" />
        <span class="flex flex-col text-text">
          <span>{{ c.name }} ({{ c.tax_id ?? t("documents.customer.noTaxId") }})</span>
          <span v-if="c.address" class="text-sm text-muted">{{ c.address }}</span>
        </span>
      </label>
      <label
        class="flex min-h-14 items-center gap-3 rounded-md border border-border bg-surface p-3"
      >
        <input v-model="choice" type="radio" name="customer" value="" class="h-5 w-5" />
        <span class="text-text">{{ t("documents.customer.new") }}</span>
      </label>
    </fieldset>
    <p v-else class="text-sm text-muted">{{ t("documents.customer.willCreate") }}</p>
  </div>
</template>
