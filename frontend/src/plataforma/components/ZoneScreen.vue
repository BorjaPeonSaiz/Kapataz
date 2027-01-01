<script setup lang="ts">
// Una sección de la zona: su título, lo último que se ha cambiado y el contenido cuando lo hay.
import { ref, watchEffect } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import LoadState from "@/components/base/LoadState.vue";

const props = defineProps<{
  title: string;
  ready: boolean;
  state: "loading" | "offline" | "error";
  done?: string;
}>();
const emit = defineEmits<{ retry: [] }>();
const { t } = useI18n();

watchEffect(() => {
  document.title = `${props.title} · ${t("app.title")}`;
});

const heading = ref<HTMLElement | null>(null);
/** Al quitar lo que tenía el foco, este vuelve al principio y no se pierde. */
defineExpose({ focusTitle: () => heading.value?.focus() });
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-6 p-4 pb-10">
    <h1 ref="heading" tabindex="-1" class="font-display text-2xl text-text outline-none">
      {{ title }}
    </h1>
    <BaseAlert v-if="done" tone="success" :title="done" />
    <LoadState
      v-if="!ready"
      :state="state"
      :loading="t('load.loading')"
      :error="t('load.error')"
      @retry="emit('retry')"
    />
    <slot v-else />
  </main>
</template>
