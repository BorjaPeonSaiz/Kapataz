<script setup lang="ts">
// El «Ver más» de un listado por páginas, con su fallo.
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";

defineProps<{ more: boolean; loading: boolean; failed: boolean }>();
const emit = defineEmits<{ more: [] }>();
const { t } = useI18n();
</script>

<template>
  <BaseAlert v-if="failed" tone="danger" :title="t('load.moreFailed')" />
  <BaseButton
    v-if="more"
    variant="secondary"
    class="self-center"
    :loading="loading"
    @click="emit('more')"
  >
    {{ t("load.more") }}
  </BaseButton>
</template>
