<script setup lang="ts">
import { computed } from "vue";
import { RouterView, useRoute } from "vue-router";
import { useI18n } from "vue-i18n";
import { spaceChanged } from "@/api/space";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import DemoBand from "@/features/demo/DemoBand.vue";
import { useSessionStore } from "@/stores/session";
import AppHeader from "./AppHeader.vue";

const { t } = useI18n();
const route = useRoute();
const session = useSessionStore();

// Solo las pantallas con sesión llevan cabecera; el acceso no.
const showHeader = computed(() => route.meta.requiresAuth === true);
const inDemo = computed(() => showHeader.value && session.user?.space === "demo");

const reload = () => window.location.reload();
</script>

<template>
  <a
    href="#contenido"
    class="sr-only-focusable focus-ring left-2 top-2 z-10 rounded-full bg-surface px-4 py-2 text-text"
  >
    {{ t("app.skipToContent") }}
  </a>
  <DemoBand v-if="inDemo" />
  <!-- Por encima de las hojas (z-50): el aviso se ve aunque haya una abierta (R8-F-05). -->
  <div
    v-if="spaceChanged"
    class="sticky top-0 z-[60] px-4 pt-2 sm:px-6"
    data-testid="space-changed"
  >
    <BaseAlert tone="danger" :title="t('demo.changed.title')">
      <template #actions>
        <BaseButton @click="reload">{{ t("demo.changed.reload") }}</BaseButton>
      </template>
    </BaseAlert>
  </div>
  <AppHeader v-if="showHeader" />
  <RouterView />
</template>
