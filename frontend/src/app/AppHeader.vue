<script setup lang="ts">
// Cabecera con sesión y menú completo (docs/11 §3, K14). Cada sección dice desde qué
// anchura está a la vista; las demás van en el menú, que se llama «Más» y, desde 1024 px, cuando
// solo le queda lo de la cuenta, «Cuenta». Si la página actual está dentro del menú, el botón lo
// dice con aria-current.
import { computed, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { navigation } from "@/api/space";
import MoreMenu, { type MenuItem } from "@/components/base/MoreMenu.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { useSpace } from "@/features/demo/useSpace";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { useSessionStore } from "@/stores/session";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const space = useSpace();
const medium = useMediaQuery("(min-width: 640px)");
const wide = useMediaQuery("(min-width: 1024px)");
const entering = ref(false);

type Section = {
  name: string;
  /** Desde qué anchura está a la vista; `menu`, nunca. */
  from: "always" | "medium" | "wide" | "menu";
  /** Rutas que son de esta sección, aparte de la suya. */
  also?: readonly string[];
};
const SECTIONS: readonly Section[] = [
  { name: "chat", from: "always", also: ["conversations"] },
  {
    name: "quotes",
    from: "always",
    also: ["quote-new", "quote", "quote-pdf", "quote-version", "quote-billing"],
  },
  {
    name: "invoices",
    from: "always",
    also: ["invoice-new", "invoice", "invoice-pdf", "invoice-correct"],
  },
  { name: "documents", from: "medium", also: ["document-review"] },
  { name: "purchases", from: "wide" },
  { name: "catalog", from: "wide" },
  { name: "profile", from: "menu" },
  { name: "settings", from: "menu", also: ["security"] },
];

const inSight = (s: Section) =>
  s.from === "always" || (s.from === "medium" && medium.value) || (s.from === "wide" && wide.value);
const links = computed(() => SECTIONS.filter(inSight));
const inMenu = computed(() => SECTIONS.filter((s) => !inSight(s)));

const items = computed<MenuItem[]>(() => [
  ...inMenu.value.map((s) => ({ key: s.name, label: t(`app.nav.${s.name}`) })),
  space.inDemo.value
    ? { key: "leave-demo", label: t("demo.menuLeave") }
    : { key: "demo", label: t(space.demoAvailable.value ? "demo.menu" : "demo.try") },
  { key: "logout", label: t("app.nav.logout") },
]);

const isCurrent = (s: Section) => route.name === s.name || !!s.also?.includes(String(route.name));
const currentInMenu = computed(() => inMenu.value.some(isCurrent));

/** El router cierra la sesión de camino al acceso, si la pantalla actual deja salir. */
async function logout() {
  if (session.leaving) return;
  session.leaving = true;
  try {
    await router.replace({ name: "login" });
  } catch {
    // El acceso no se ha podido cargar (sin red, o un despliegue nuevo): se decide abajo.
  }
  session.leaving = false;
  // Cerrada, pero sin haber llegado al acceso: recargar quita de la pantalla y de la memoria lo que
  // quede de la cuenta (S10-23).
  if (!session.user && router.currentRoute.value.name !== "login") navigation.reload("/acceso");
}

function onMenu(key: string) {
  if (key === "demo") entering.value = true;
  else if (key === "leave-demo") void space.leave();
  else if (key === "logout") void logout();
  else void router.push({ name: key });
}

const BASE =
  "focus-ring inline-flex min-h-11 items-center border-b-4 px-2 text-sm font-medium no-underline sm:px-3 sm:text-base";
</script>

<template>
  <header
    class="relative flex h-[var(--app-header-h)] items-center justify-between gap-2 border-b border-border bg-surface px-2 sm:px-6"
    data-testid="app-header"
  >
    <span class="font-display text-xl font-semibold text-text max-[480px]:sr-only">{{
      t("app.name")
    }}</span>
    <nav :aria-label="t('app.nav.label')" class="flex items-center min-[360px]:gap-1">
      <RouterLink
        v-for="l in links"
        :key="l.name"
        v-slot="{ href, navigate }"
        :to="{ name: l.name }"
        custom
      >
        <a
          :href="href"
          :aria-current="isCurrent(l) ? 'page' : undefined"
          :class="[
            BASE,
            isCurrent(l)
              ? 'border-primary bg-surface-alt text-text'
              : 'border-transparent text-primary',
          ]"
          @click="navigate"
        >
          {{ t(`app.nav.${l.name}`) }}
        </a>
      </RouterLink>
      <MoreMenu
        :label="wide ? t('app.nav.account') : t('app.nav.moreLabel')"
        :button-label="wide ? t('app.nav.account') : t('app.nav.more')"
        :items="items"
        :current="currentInMenu"
        @select="onMenu"
      />
    </nav>
    <p
      v-if="session.closing"
      role="status"
      class="absolute right-2 top-full z-30 mt-1 rounded-md bg-surface px-4 py-2 text-text shadow-2 sm:right-6"
    >
      {{ t("app.nav.loggingOut") }}
    </p>
    <DemoEnterSheet v-if="entering" @close="entering = false" />
  </header>
</template>
