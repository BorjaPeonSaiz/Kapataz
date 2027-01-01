<script setup lang="ts">
// El servidor no ha aceptado el guardado automático: por qué, y «Volver a intentarlo».
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import SupportText from "@/components/base/SupportText.vue";

/** `errorKey`: clave de i18n del motivo. */
defineProps<{ errorKey: string }>();
const emit = defineEmits<{ retry: [] }>();
const { t } = useI18n();
</script>

<template>
  <BaseAlert tone="danger" :title="t('quotes.editor.save.error')">
    <SupportText :text="t(errorKey)" />
    <template #actions>
      <BaseButton write variant="secondary" @click="emit('retry')">
        {{ t("quotes.editor.save.retry") }}
      </BaseButton>
    </template>
  </BaseAlert>
</template>
