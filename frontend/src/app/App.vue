<script setup lang="ts">
import { computed } from "vue";
import { RouterLink, RouterView, useRoute } from "vue-router";
import { useI18n } from "vue-i18n";

const { t } = useI18n();
const route = useRoute();

// Solo las pantallas con sesión llevan cabecera; el acceso no. El menú completo llega
// con RF-CF-03 (Bloque 10).
const showHeader = computed(() => route.meta.requiresAuth === true);

const links = [
  { name: "chat", label: "app.nav.chat", names: ["chat"] },
  { name: "documents", label: "app.nav.documents", names: ["documents", "document-review"] },
  {
    name: "quotes",
    label: "app.nav.quotes",
    names: ["quotes", "quote-new", "quote", "quote-pdf", "quote-version", "catalog"],
  },
] as const;

// "Documentos" también está activo en el detalle de un documento.
const isCurrent = (names: readonly string[]) => names.includes(String(route.name));

const BASE =
  "focus-ring inline-flex min-h-11 items-center border-b-4 px-2 text-sm font-medium no-underline sm:px-3 sm:text-base";
</script>

<template>
  <a
    href="#contenido"
    class="sr-only-focusable focus-ring left-2 top-2 z-10 rounded-full bg-surface px-4 py-2 text-text"
  >
    {{ t("app.skipToContent") }}
  </a>
  <header
    v-if="showHeader"
    class="flex h-[var(--app-header-h)] items-center justify-between gap-2 border-b border-border bg-surface px-4 sm:px-6"
    data-testid="app-header"
  >
    <span class="font-display text-xl font-semibold text-text max-[380px]:sr-only">{{
      t("app.name")
    }}</span>
    <nav :aria-label="t('app.nav.label')" class="flex items-center gap-1">
      <RouterLink
        v-for="l in links"
        :key="l.name"
        v-slot="{ href, navigate }"
        :to="{ name: l.name }"
        custom
      >
        <a
          :href="href"
          :aria-current="isCurrent(l.names) ? 'page' : undefined"
          :class="[
            BASE,
            isCurrent(l.names)
              ? 'border-primary bg-surface-alt text-text'
              : 'border-transparent text-primary',
          ]"
          @click="navigate"
        >
          {{ t(l.label) }}
        </a>
      </RouterLink>
    </nav>
  </header>
  <RouterView />
</template>
