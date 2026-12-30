<script setup lang="ts">
// Lo que se ve de una pantalla, o de una parte, mientras no tiene sus datos (docs/11 §13.1): el
// esqueleto, sin conexión o el fallo, con su reintento. El hueco es el esqueleto propio.
import { watch } from "vue";
import { useI18n } from "vue-i18n";
import { online } from "@/lib/online";
import BaseAlert from "./BaseAlert.vue";
import BaseButton from "./BaseButton.vue";

const props = defineProps<{
  state: "loading" | "offline" | "error";
  loading: string;
  error: string;
}>();
const emit = defineEmits<{ retry: [] }>();
const { t } = useI18n();
// Es lo que promete el aviso: al volver la red, se carga.
watch(online, (now) => {
  if (now && props.state === "offline") emit("retry");
});
</script>

<template>
  <div v-if="state === 'loading'" aria-busy="true" data-testid="skeleton">
    <slot>
      <div class="h-16 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none" />
    </slot>
    <p class="sr-only" role="status">{{ loading }}</p>
  </div>
  <BaseAlert
    v-else
    :tone="state === 'offline' ? 'warning' : 'danger'"
    :title="state === 'offline' ? t('common.offline') : error"
  >
    <template #actions>
      <BaseButton variant="secondary" @click="emit('retry')">{{ t("common.retry") }}</BaseButton>
    </template>
  </BaseAlert>
</template>
