<script setup lang="ts">
// Esqueleto, no encontrado, error y sin conexión de las pantallas de un presupuesto (docs/07 §5.7).
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import type { LoadState } from "./useLoadQuote";

defineProps<{ state: Exclude<LoadState, "ready"> }>();
defineEmits<{ retry: [] }>();
const { t } = useI18n();
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <!-- Sin presupuesto no hay número que poner de título, pero la pantalla lleva su h1 (CA-PR-113). -->
    <h1 class="sr-only">{{ t("quotes.editor.untitled") }}</h1>
    <div
      v-if="state === 'loading'"
      :aria-busy="true"
      class="flex flex-col gap-3"
      data-testid="skeleton"
    >
      <div class="h-8 w-48 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none" />
      <div
        v-for="n in 3"
        :key="n"
        class="h-20 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
      <p class="sr-only" role="status">{{ t("quotes.editor.loading") }}</p>
    </div>
    <template v-else-if="state === 'notFound'">
      <BaseAlert tone="danger" :title="t('quotes.editor.notFound')" />
      <LinkButton :to="{ name: 'quotes' }" variant="secondary">{{
        t("quotes.editor.goList")
      }}</LinkButton>
    </template>
    <BaseAlert v-else-if="state === 'offline'" tone="warning" :title="t('quotes.offline.title')">
      {{ t("quotes.offline.body") }}
      <template #actions>
        <BaseButton variant="secondary" @click="$emit('retry')">{{
          t("quotes.editor.retry")
        }}</BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else tone="danger" :title="t('quotes.editor.loadError')">
      <template #actions>
        <BaseButton variant="secondary" @click="$emit('retry')">{{
          t("quotes.editor.retry")
        }}</BaseButton>
      </template>
    </BaseAlert>
  </main>
</template>
