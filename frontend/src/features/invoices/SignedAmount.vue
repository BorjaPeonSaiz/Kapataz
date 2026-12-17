<script setup lang="ts">
// Un importe del servidor que puede ser negativo (docs/08 §13): se lee «menos», nunca va solo en
// rojo ni entre paréntesis. Quitar el signo de la cadena no es calcular (RN-02).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatMoney } from "@/lib/format";

const props = defineProps<{ value: string | null | undefined }>();
const { t } = useI18n();

const negative = computed(() => (props.value ?? "").trim().startsWith("-"));
const shown = computed(() =>
  formatMoney(negative.value ? props.value!.trim().slice(1) : props.value),
);
</script>

<template>
  <span class="num whitespace-nowrap"
    ><template v-if="negative"
      ><span class="sr-only">{{ t("common.minus") }} </span
      ><span aria-hidden="true">−</span></template
    >{{ shown }}</span
  >
</template>
