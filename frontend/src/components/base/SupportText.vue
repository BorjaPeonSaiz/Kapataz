<script setup lang="ts">
// Un texto de la app en el que «escríbenos» es un enlace de correo, si hay dirección de soporte
// (docs/11 §12). Así vale para cualquier mensaje, también los que llegan ya traducidos.
import { computed } from "vue";
import { mailto, supportEmail } from "@/lib/support";

const props = defineProps<{ text: string }>();

const parts = computed(() =>
  supportEmail.value ? props.text.split(/(\bescríbenos\b)/i) : [props.text],
);
</script>

<template>
  <template v-for="(part, i) in parts" :key="i"
    ><a
      v-if="i % 2 && supportEmail"
      :href="mailto(supportEmail)"
      :title="supportEmail"
      class="focus-ring font-semibold text-current underline"
      >{{ part }}</a
    ><template v-else>{{ part }}</template></template
  >
</template>
