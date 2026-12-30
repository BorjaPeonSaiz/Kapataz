<script setup lang="ts">
// «Probar con datos de ejemplo» en los estados vacíos (docs/11 §7). En la demostración no sale, y sin
// suscripción solo si los datos ya están cargados: no se podrían cargar (RN-12).
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import { useQuotesStore } from "@/stores/quotes";
import DemoEnterSheet from "./DemoEnterSheet.vue";
import { useSpace } from "./useSpace";

const { t } = useI18n();
const space = useSpace();
const account = useQuotesStore();
const open = ref(false);

const offered = computed(
  () => !space.inDemo.value && (space.demoAvailable.value || !account.readOnly),
);
</script>

<template>
  <div v-if="offered">
    <BaseButton variant="ghost" @click="open = true">{{ t("demo.try") }}</BaseButton>
    <!-- El texto de alrededor va centrado; el de la hoja, no. -->
    <DemoEnterSheet v-if="open" class="text-left" @close="open = false" />
  </div>
</template>
