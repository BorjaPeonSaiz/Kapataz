<script setup lang="ts">
// Un campo de la extracción: etiqueta, control, insignia «Revisa este dato» (si es dudoso) y
// «Verlo en el documento» cuando la API da la posición (docs/05 §5.2).
import { computed, inject } from "vue";
import { useI18n } from "vue-i18n";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { REVIEW_CONTEXT } from "./context";

const props = defineProps<{
  /** Ruta del campo en la extracción: `customer.tax_id`, `lines[2].amount`… */
  path: string;
  label: string;
  type?: string;
  inputmode?: "text" | "decimal" | "numeric";
  maxlength?: number;
  /** Ayuda breve bajo el campo. */
  help?: string;
}>();
const model = defineModel<string>({ default: "" });

const { t } = useI18n();
const ctx = inject(REVIEW_CONTEXT)!;

const info = computed(() => ctx.infos.value[props.path]);
const error = computed(() => ctx.errors.value[props.path]);
const readonly = computed(() => ctx.readonly.value);
const hint = computed(() => {
  const noLocation =
    info.value?.doubtful && !info.value.location ? t("documents.review.noLocation") : undefined;
  return [props.help, noLocation].filter(Boolean).join(" ") || undefined;
});
</script>

<template>
  <div
    :data-field="path"
    class="flex flex-col gap-1"
    :class="
      info?.doubtful && !readonly
        ? error
          ? 'border-l-4 border-danger pl-3'
          : 'border-l-4 border-warning pl-3'
        : ''
    "
    @focusin="ctx.focused(path)"
  >
    <div v-if="info?.doubtful && !readonly" class="flex flex-wrap items-center gap-2">
      <BaseBadge tone="warning">
        {{ t("documents.review.flag") }}<template v-if="info.n"> · {{ info.n }}</template>
      </BaseBadge>
      <BaseButton v-if="info.location" variant="ghost" @click="ctx.showInPdf(path)">
        {{ t("documents.review.showInPdf") }}
      </BaseButton>
    </div>
    <BaseField
      v-model="model"
      :label="label"
      :type="type"
      :inputmode="inputmode"
      :maxlength="maxlength"
      :readonly="readonly"
      :error="error"
      :hint="hint"
    />
  </div>
</template>
