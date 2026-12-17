<script setup lang="ts">
// Banda de la demostración (docs/08 §6.1, CA-FA-06): en todas las pantallas con sesión, en el
// orden de lectura tras el enlace de salto. No es fija sobre el contenido, para no tapar el foco
// (WCAG 2.4.11); su alto se publica en `--demo-band-h` para las pantallas de alto completo.
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { useSpace } from "./useSpace";

const { t } = useI18n();
const space = useSpace();
const root = ref<HTMLElement | null>(null);
let observer: ResizeObserver | null = null;

const publish = (height: number) =>
  document.documentElement.style.setProperty("--demo-band-h", `${Math.ceil(height)}px`);

onMounted(() => {
  const el = root.value;
  if (!el) return;
  publish(el.getBoundingClientRect().height);
  if (typeof ResizeObserver !== "function") return;
  observer = new ResizeObserver(([entry]) => publish(entry?.contentRect.height ?? 0));
  observer.observe(el);
});
onBeforeUnmount(() => {
  observer?.disconnect();
  document.documentElement.style.removeProperty("--demo-band-h");
});
</script>

<template>
  <div ref="root" class="px-4 pt-2 sm:px-6" data-testid="demo-band">
    <BaseAlert tone="warning" quiet :title="t('demo.band')">
      <p v-if="space.problem.value" class="font-semibold">{{ t("demo.failed") }}</p>
      <template #actions>
        <BaseButton variant="secondary" :loading="space.switching.value" @click="space.leave()">
          {{ t("demo.leave") }}
        </BaseButton>
      </template>
    </BaseAlert>
  </div>
</template>
