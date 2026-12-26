<script setup lang="ts">
// «¿Salir sin guardar?»: la pregunta de `useLeaveGuard`.
import { useI18n } from "vue-i18n";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";

const emit = defineEmits<{ answer: [leave: boolean] }>();
const { t } = useI18n();
</script>

<template>
  <ConfirmSheet
    :title="t('quotes.editor.leave.title')"
    :body="t('quotes.editor.leave.body')"
    :confirm-label="t('quotes.editor.leave.leave')"
    :cancel-label="t('quotes.editor.leave.stay')"
    @confirm="emit('answer', true)"
    @cancel="emit('answer', false)"
  />
</template>
