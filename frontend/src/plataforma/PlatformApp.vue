<script setup lang="ts">
// La página de la zona de superadministración (docs/11 §12): menú, quién ha entrado y «Salir».
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, RouterView, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { online } from "@/lib/online";
import { leave } from "./api";
import { SECTIONS } from "./router";
import { admin, sessionClosed, watchSession } from "./session";

const { t } = useI18n();
const router = useRouter();

const leaving = ref(false);
const leaveFailed = ref(false);
async function goOut() {
  leaving.value = true;
  leaveFailed.value = false;
  const r = await leave();
  leaving.value = false;
  // Si ya no había sesión, la ha quitado el cliente de la API.
  if (r.ok) sessionClosed();
  else if (admin.value) leaveFailed.value = true;
}

let stopWatching = () => {};
onMounted(() => (stopWatching = watchSession()));
onBeforeUnmount(() => stopWatching());

// Sin sesión no se queda en pantalla ningún dato: la sección se quita antes de llegar al acceso.
watch(admin, (now, before) => {
  if (!now && before) void router.replace({ name: "entry" });
});
</script>

<template>
  <a
    href="#contenido"
    class="sr-only-focusable focus-ring left-2 top-2 z-10 rounded-full bg-surface px-4 py-2 text-text"
  >
    {{ t("app.skip") }}
  </a>
  <header v-if="admin" class="border-b border-border bg-surface">
    <div class="mx-auto flex max-w-column flex-wrap items-center justify-between gap-x-4 px-4 py-2">
      <p class="font-display text-lg text-text">{{ t("app.title") }}</p>
      <div class="flex min-w-0 items-center justify-between gap-2">
        <span class="min-w-0 break-all text-sm text-muted">{{ admin.email }}</span>
        <BaseButton write variant="ghost" :loading="leaving" @click="goOut">
          {{ t("app.leave") }}
        </BaseButton>
      </div>
      <nav :aria-label="t('app.sections')" class="-mx-2 flex w-full flex-wrap">
        <RouterLink
          v-for="s in SECTIONS"
          :key="s.name"
          :to="{ name: s.name }"
          class="focus-ring inline-flex min-h-11 items-center border-b-4 border-transparent px-2 font-medium no-underline sm:px-3"
          exact-active-class="!border-primary bg-surface-alt text-text"
        >
          {{ t(`app.nav.${s.name}`) }}
        </RouterLink>
      </nav>
    </div>
  </header>
  <div v-if="!online || leaveFailed" class="mx-auto max-w-column px-4 pt-4">
    <BaseAlert v-if="!online" id="offline-notice" tone="warning" :title="t('app.offline')" />
    <BaseAlert v-else tone="danger" :title="t('app.leaveFailed')" />
  </div>
  <RouterView v-slot="{ Component, route }">
    <component :is="Component" v-if="admin || route.name === 'entry'" />
  </RouterView>
</template>
