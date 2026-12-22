<script setup lang="ts">
// Un importe del servidor que puede ser negativo (docs/08 §13): se lee «menos», nunca va solo en
// rojo ni entre paréntesis, y se pinta con el signo menos tipográfico, no con el guion. Quitar o
// poner el signo de la cadena no es calcular (RN-02).
//
// El lector de pantalla lee la frase entera («menos 15,00 €») y no la versión visible: un espacio
// al final de un texto oculto se pierde en algunos navegadores y quedaba «menos15,00 €» (R8-F-06).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatMoney } from "@/lib/format";

const props = defineProps<{
  value: string | null | undefined;
  /**
   * El importe se resta (retención, garantía): se enseña con el signo contrario. En una
   * rectificativa por diferencias llega negativo y se suma (R8-F-04).
   */
  subtract?: boolean;
}>();
const { t } = useI18n();

const raw = computed(() => (props.value ?? "").trim());
const signed = computed(() => raw.value.startsWith("-"));
const zero = computed(() => raw.value === "" || Number(raw.value) === 0);
const negative = computed(() => !zero.value && signed.value !== !!props.subtract);
const shown = computed(() => formatMoney(signed.value ? raw.value.slice(1) : props.value));
</script>

<template>
  <span class="num whitespace-nowrap"
    ><template v-if="negative"
      ><span class="sr-only">{{ t("common.minus") }} {{ shown }}</span
      ><span aria-hidden="true">−{{ shown }}</span></template
    ><template v-else>{{ shown }}</template></span
  >
</template>
