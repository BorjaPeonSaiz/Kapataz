<script setup lang="ts">
// Cabecera con sesión (docs/08 §3.2, E7). El menú completo es del Bloque 10. Por debajo de
// 640 px: Chat · Presupuestos · Facturas · Más, y «Más» lleva Documentos, Compras (docs/10, C6),
// Mis datos y la demostración; desde 640 px, Documentos pasa a la vista. Si la página actual está
// dentro de «Más», el botón lo dice con aria-current.
import { computed, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import MoreMenu, { type MenuItem } from "@/components/base/MoreMenu.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { useSpace } from "@/features/demo/useSpace";
import { useMediaQuery } from "@/lib/useMediaQuery";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const space = useSpace();
const wide = useMediaQuery("(min-width: 640px)");
const entering = ref(false);

const DOCUMENTS = ["documents", "document-review"];
/** Las que están en «Más» en todas las anchuras. */
const ALWAYS_IN_MORE = ["purchases", "profile"];

const links = computed(() => [
  { name: "chat", label: "app.nav.chat", names: ["chat"] },
  ...(wide.value ? [{ name: "documents", label: "app.nav.documents", names: DOCUMENTS }] : []),
  {
    name: "quotes",
    label: "app.nav.quotes",
    names: [
      "quotes",
      "quote-new",
      "quote",
      "quote-pdf",
      "quote-version",
      "quote-billing",
      "catalog",
    ],
  },
  {
    name: "invoices",
    label: "app.nav.invoices",
    names: ["invoices", "invoice-new", "invoice", "invoice-pdf", "invoice-correct"],
  },
]);

const items = computed<MenuItem[]>(() => [
  ...(wide.value ? [] : [{ key: "documents", label: t("app.nav.documents") }]),
  { key: "purchases", label: t("app.nav.purchases") },
  { key: "profile", label: t("app.nav.profile") },
  space.inDemo.value
    ? { key: "leave-demo", label: t("demo.menuLeave") }
    : { key: "demo", label: t("demo.menu") },
]);

const isCurrent = (names: readonly string[]) => names.includes(String(route.name));
const inMore = computed(() => isCurrent(ALWAYS_IN_MORE) || (!wide.value && isCurrent(DOCUMENTS)));

function onMenu(key: string) {
  if (["documents", "purchases", "profile"].includes(key)) void router.push({ name: key });
  else if (key === "demo") entering.value = true;
  else if (key === "leave-demo") void space.leave();
}

const BASE =
  "focus-ring inline-flex min-h-11 items-center border-b-4 px-2 text-sm font-medium no-underline sm:px-3 sm:text-base";
</script>

<template>
  <header
    class="flex h-[var(--app-header-h)] items-center justify-between gap-2 border-b border-border bg-surface px-2 sm:px-6"
    data-testid="app-header"
  >
    <span class="font-display text-xl font-semibold text-text max-[480px]:sr-only">{{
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
      <MoreMenu
        :label="t('app.nav.moreLabel')"
        :button-label="t('app.nav.more')"
        :items="items"
        :current="inMore"
        @select="onMenu"
      />
    </nav>
    <DemoEnterSheet v-if="entering" @close="entering = false" />
  </header>
</template>
