<script setup lang="ts">
// Campos de un concepto del catálogo; los usan la hoja del catálogo y «Guardar en el catálogo»
// del editor. Los errores y el aviso de nombre repetido llegan ya resueltos.
import { useI18n } from "vue-i18n";
import BaseField from "@/components/base/BaseField.vue";
import { unitChoices, unitLabel } from "@/features/quotes/units";
import type { CatalogDraft, CatalogErrors } from "./form";

defineProps<{ errors: CatalogErrors; duplicate?: boolean }>();
const draft = defineModel<CatalogDraft>({ required: true });
const { t } = useI18n();
</script>

<template>
  <div class="flex flex-col gap-3">
    <BaseField
      v-model="draft.concept"
      :label="t('catalog.form.name')"
      :maxlength="200"
      autocomplete="off"
      :error="
        errors.concept
          ? t(`catalog.form.${errors.concept}`)
          : duplicate
            ? t('catalog.form.duplicate')
            : ''
      "
    />
    <div class="grid grid-cols-2 gap-3">
      <BaseField
        v-model="draft.price"
        :label="t('catalog.form.price')"
        inputmode="decimal"
        autocomplete="off"
        :error="errors.price ? t(`catalog.form.${errors.price}`) : ''"
      />
      <div class="flex flex-col gap-1">
        <label for="catalog-unit" class="text-sm font-medium text-text">{{
          t("catalog.form.unit")
        }}</label>
        <select
          id="catalog-unit"
          v-model="draft.unit"
          class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
        >
          <option v-for="u in unitChoices(draft.unit)" :key="u" :value="u">
            {{ unitLabel(t, u) }}
          </option>
        </select>
      </div>
    </div>
    <div>
      <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
        <input
          v-model="draft.isMaterial"
          type="checkbox"
          class="focus-ring h-5 w-5 shrink-0"
          aria-describedby="catalog-material-help"
        />
        {{ t("catalog.form.material") }}
      </label>
      <p id="catalog-material-help" class="text-sm text-muted">
        {{ t("catalog.form.materialHelp") }}
      </p>
    </div>
  </div>
</template>
