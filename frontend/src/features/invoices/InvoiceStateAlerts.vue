<script setup lang="ts">
// Esqueleto, no encontrada, error y sin conexión de las pantallas de una factura. `title` es el
// de la pantalla, sin el número, que todavía no se sabe.
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import type { LoadState } from "./useLoadInvoice";

defineProps<{ state: Exclude<LoadState, "ready">; title: string }>();
defineEmits<{ retry: [] }>();
const { t } = useI18n();
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <h1 class="sr-only">{{ title }}</h1>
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
      <p class="sr-only" role="status">{{ t("invoices.editor.loading") }}</p>
    </div>
    <template v-else-if="state === 'notFound'">
      <BaseAlert tone="danger" :title="t('invoices.editor.notFound')" />
      <LinkButton :to="{ name: 'invoices' }" variant="secondary">
        {{ t("invoices.editor.goList") }}
      </LinkButton>
    </template>
    <BaseAlert v-else-if="state === 'offline'" tone="warning" :title="t('invoices.list.offline')">
      <template #actions>
        <BaseButton variant="secondary" @click="$emit('retry')">
          {{ t("invoices.editor.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else tone="danger" :title="t('invoices.editor.loadError')">
      <template #actions>
        <BaseButton variant="secondary" @click="$emit('retry')">
          {{ t("invoices.editor.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
  </main>
</template>
