<script setup lang="ts">
// Qué ha pasado al compartir el PDF (docs/07 §6.4). Cerrar el menú no es un error: si el
// presupuesto acaba de pasar a «Enviado», se dice; si ya lo estaba, no hace falta contar nada.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import type { DeliveryNotice } from "./usePdfDelivery";

const props = defineProps<{ notice: DeliveryNotice; justSent?: boolean }>();
const emit = defineEmits<{ share: [] }>();
const { t } = useI18n();

const content = computed(() => {
  switch (props.notice) {
    case "cancelled":
      return props.justSent ? { tone: "info" as const, title: t("quotes.send.aborted") } : null;
    case "tap":
      return {
        tone: "success" as const,
        title: t(props.justSent ? "quotes.send.tapToShare" : "quotes.pdf.tapToShare"),
      };
    case "failed":
      return { tone: "warning" as const, title: t("quotes.pdf.shareFailed") };
    default:
      return null;
  }
});
</script>

<template>
  <BaseAlert v-if="content" :tone="content.tone" :title="content.title">
    <template v-if="notice !== 'failed'" #actions>
      <BaseButton variant="secondary" @click="emit('share')">{{
        t("quotes.pdf.share")
      }}</BaseButton>
    </template>
  </BaseAlert>
</template>
