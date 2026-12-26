<script setup lang="ts">
// Qué es el documento (docs/10 §6, RN-14): tuyo, de un proveedor u otra cosa que no se importa.
import { useId } from "vue";
import { useI18n } from "vue-i18n";
import { OWN_KINDS, SUPPLIER_KINDS, type KindChoice } from "./kinds";

defineProps<{
  label: string;
  hint?: string;
  readonly?: boolean;
  /** Ofrece «Otro (no se importa)». */
  withOther?: boolean;
}>();
const kind = defineModel<KindChoice>({ required: true });

const { t } = useI18n();
const id = useId();
</script>

<template>
  <div data-field="kind" class="flex flex-col gap-1">
    <label :for="id" class="text-sm font-medium text-text">{{ label }}</label>
    <select
      :id="id"
      v-model="kind"
      :disabled="readonly"
      :aria-describedby="hint ? `${id}-hint` : undefined"
      class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
    >
      <option value="" disabled>{{ t("documents.kindSelect.choose") }}</option>
      <optgroup :label="t('documents.kindSelect.own')">
        <option v-for="k in OWN_KINDS" :key="k" :value="k">{{ t(`documents.kind.${k}`) }}</option>
      </optgroup>
      <optgroup :label="t('documents.kindSelect.supplier')">
        <option v-for="k in SUPPLIER_KINDS" :key="k" :value="k">
          {{ t(`documents.kind.${k}`) }}
        </option>
      </optgroup>
      <option v-if="withOther" value="otro">{{ t("documents.kindSelect.other") }}</option>
    </select>
    <p v-if="hint" :id="`${id}-hint`" class="text-sm text-muted">{{ hint }}</p>
  </div>
</template>
