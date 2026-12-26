<script setup lang="ts">
// Con quién se enlaza el documento: un cliente (RF-IN-08, docs/05 §5.5) o, si es una compra, un
// proveedor (RF-CM-02). Nunca se fusiona sin que la persona lo elija.
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import type { CustomerCandidates, SupplierCandidates } from "./api";

defineProps<{
  party: "customer" | "supplier";
  candidates: CustomerCandidates | SupplierCandidates | null;
  refreshed?: boolean;
  readonly?: boolean;
}>();
/** Id del elegido; cadena vacía = uno nuevo. */
const choice = defineModel<string>({ default: "" });

const { t } = useI18n();
</script>

<template>
  <div v-if="candidates && !readonly" class="flex flex-col gap-2">
    <p v-if="refreshed" role="status" class="text-sm text-muted">
      {{ t(`documents.${party}.refreshed`) }}
    </p>
    <BaseAlert
      v-if="candidates.same_tax_id"
      tone="success"
      :title="t(`documents.${party}.title`)"
      quiet
    >
      {{
        t(`documents.${party}.existing`, {
          name: candidates.same_tax_id.name,
          taxId: candidates.same_tax_id.tax_id ?? t(`documents.${party}.noTaxId`),
        })
      }}
    </BaseAlert>
    <fieldset v-else-if="candidates.similar.length" class="flex flex-col gap-2">
      <legend class="mb-1 text-text">{{ t(`documents.${party}.pick`) }}</legend>
      <label
        v-for="c in candidates.similar"
        :key="c.id"
        class="flex min-h-14 items-start gap-3 rounded-md border border-border bg-surface p-3"
      >
        <input v-model="choice" type="radio" name="customer" :value="c.id" class="mt-1 h-5 w-5" />
        <span class="flex flex-col text-text">
          <span>{{ c.name }} ({{ c.tax_id ?? t(`documents.${party}.noTaxId`) }})</span>
          <span v-if="c.address" class="text-sm text-muted">{{ c.address }}</span>
        </span>
      </label>
      <label
        class="flex min-h-14 items-center gap-3 rounded-md border border-border bg-surface p-3"
      >
        <input v-model="choice" type="radio" name="customer" value="" class="h-5 w-5" />
        <span class="text-text">{{ t(`documents.${party}.new`) }}</span>
      </label>
    </fieldset>
    <p v-else class="text-sm text-muted">{{ t(`documents.${party}.willCreate`) }}</p>
  </div>
</template>
