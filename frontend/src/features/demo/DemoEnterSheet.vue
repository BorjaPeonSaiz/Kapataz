<script setup lang="ts">
// Hoja «Entrar en la demostración» (docs/08 §6.1). Sin datos de ejemplo cargados, el botón se
// queda deshabilitado con el motivo.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useSpace } from "./useSpace";

const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const space = useSpace();

const unavailable = computed(
  () => !space.demoAvailable.value || space.problem.value === "unavailable",
);
</script>

<template>
  <ConfirmSheet
    :title="t('demo.enter.title')"
    :body="t('demo.enter.body')"
    :confirm-label="t('demo.enter.confirm')"
    :cancel-label="t('demo.enter.cancel')"
    :loading="space.switching.value"
    :confirm-disabled="unavailable"
    :disabled-reason="t('demo.enter.unavailable')"
    @confirm="space.enter()"
    @cancel="emit('close')"
  >
    <BaseAlert v-if="space.problem.value === 'failed'" tone="danger" :title="t('demo.failed')" />
  </ConfirmSheet>
</template>
