<script setup lang="ts">
// Esqueleto, no encontrada, error y sin conexión de las pantallas de una factura. `title` es el
// de la pantalla, sin el número, que todavía no se sabe.
import { useI18n } from "vue-i18n";
import type { ViewState } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import LoadState from "@/components/base/LoadState.vue";

defineProps<{ state: Exclude<ViewState, "ready">; title: string }>();
defineEmits<{ retry: [] }>();
const { t } = useI18n();
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <h1 class="sr-only">{{ title }}</h1>
    <template v-if="state === 'notFound'">
      <BaseAlert tone="danger" :title="t('invoices.editor.notFound')" />
      <LinkButton :to="{ name: 'invoices' }" variant="secondary">
        {{ t("invoices.editor.goList") }}
      </LinkButton>
    </template>
    <LoadState
      v-else
      :state="state"
      :loading="t('invoices.editor.loading')"
      :error="t('invoices.editor.loadError')"
      @retry="$emit('retry')"
    >
      <div class="flex flex-col gap-3">
        <div class="h-8 w-48 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none" />
        <div
          v-for="n in 3"
          :key="n"
          class="h-20 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
        />
      </div>
    </LoadState>
  </main>
</template>
