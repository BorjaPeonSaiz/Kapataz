<script setup lang="ts">
// Chip de estado del presupuesto: siempre icono más texto (docs/07 §3.2), sin candado.
import { useI18n } from "vue-i18n";
import BaseBadge from "@/components/base/BaseBadge.vue";
import { statusIcon, statusTone, type DisplayState } from "./status";

defineProps<{ state: DisplayState }>();
const { t } = useI18n();
</script>

<template>
  <BaseBadge :tone="statusTone(state)" :icon="statusIcon(state)" class="shrink-0">
    {{ t(`quotes.status.${state}`) }}
  </BaseBadge>
</template>
