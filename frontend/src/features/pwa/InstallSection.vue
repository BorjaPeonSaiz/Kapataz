<script setup lang="ts">
// «Instalar Kapataz» en Ajustes (docs/11 §11). Instalada, o si el navegador no puede, no está.
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import { install, installWay } from "./install";

const { t } = useI18n();
</script>

<template>
  <section
    v-if="installWay"
    class="flex flex-col gap-3"
    aria-labelledby="settings-install"
    data-testid="install-section"
  >
    <h2 id="settings-install" class="font-display text-xl text-text">
      {{ t("pwa.install.title") }}
    </h2>
    <p class="text-text">{{ t("pwa.install.body") }}</p>
    <BaseButton
      v-if="installWay === 'button'"
      class="self-start"
      variant="secondary"
      @click="install"
    >
      {{ t("pwa.install.action") }}
    </BaseButton>
    <p v-else class="text-text">{{ t("pwa.install.ios") }}</p>
  </section>
</template>
