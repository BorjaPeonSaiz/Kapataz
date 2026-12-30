<script setup lang="ts">
// Avisos de toda la app, de uno en uno: sin conexión, versión nueva y la sugerencia de instalarla
// (docs/11 §11). Se quedan arriba al desplazar, porque explican por qué hay botones apagados, y por
// debajo de las hojas (z-50): con una abierta no se puede actualizar y perder lo escrito en ella.
// Su alto se publica en `--app-notices-h`, para el chat y para que no tapen el foco (WCAG 2.4.11).
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { getVersion } from "@/features/settings/api";
import { online } from "@/lib/online";
import { hasUnsavedWork } from "@/lib/unsavedWork";
import { usePublishedHeight } from "@/lib/usePublishedHeight";
import { useShortViewport } from "@/lib/useShortViewport";
import { useSessionStore } from "@/stores/session";
import { install, suggesting } from "./install";
import { activateUpdate, page, updateReady } from "./updates";

const BACK_MS = 3_000;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const session = useSessionStore();
/** Con el teclado abierto casi no queda pantalla: solo el título. */
const short = useShortViewport();
const root = ref<HTMLElement | null>(null);
usePublishedHeight(root, "--app-notices-h");

// Al abrirla sin conexión ya lo dice la pantalla entera (OfflineStart).
const opening = computed(() => session.unreachable && route.meta.requiresAuth === true);

const back = ref(false);
let backTimer: ReturnType<typeof setTimeout> | undefined;
watch(online, (now) => {
  clearTimeout(backTimer);
  back.value = now;
  if (now) backTimer = setTimeout(() => (back.value = false), BACK_MS);
});

const shown = computed(() => {
  if (opening.value) return null;
  if (!online.value) return "offline";
  if (back.value) return "back";
  if (updateReady.value) return "update";
  return suggesting.value ? "install" : null;
});

// --- Versión nueva ----------------------------------------------------------------------

/** La desplegada: `/api/health` no pasa por el service worker (ADR-032). */
const version = ref<string | null>(null);
watch(
  updateReady,
  async (ready) => {
    if (ready) version.value = await getVersion();
  },
  { immediate: true },
);

const asking = ref(false);
const updating = ref(false);
/** Adónde va tras actualizar; nulo, a la misma pantalla. */
let destination: string | null = null;

function askToUpdate(to: string | null = null) {
  destination = to;
  if (hasUnsavedWork()) asking.value = true;
  else void update();
}

// Si otra pestaña la ha activado, las pantallas que esta no había cargado ya no están en ningún
// sitio: en vez de un enlace muerto, se actualiza y se sigue hacia allí.
const stopListening = router.onError((_, to) => {
  if (updateReady.value && online.value && !session.leaving) askToUpdate(to.fullPath);
});
onBeforeUnmount(stopListening);

/** Sale antes a una pantalla vacía: así decide la misma guarda con la que se sale de un editor. */
async function update() {
  asking.value = false;
  updating.value = true;
  const to = destination ?? route.fullPath;
  await router.replace({ name: "updating" });
  if (router.currentRoute.value.name === "updating") {
    await activateUpdate();
    page.replace(to);
    return;
  }
  updating.value = false;
}

onBeforeUnmount(() => clearTimeout(backTimer));
</script>

<template>
  <!-- La región viva existe siempre: si naciera con el texto dentro, muchos lectores no la leerían.
       Los avisos de dentro no son otra. -->
  <div ref="root" role="status" class="sticky top-0 z-40" data-testid="app-notices">
    <div v-if="shown" class="bg-bg px-4 py-2 sm:px-6">
      <BaseAlert
        v-if="shown === 'offline'"
        id="offline-notice"
        role="none"
        tone="warning"
        :title="t('pwa.offline.title')"
      >
        <span :class="{ 'sr-only': short }">{{ t("pwa.offline.body") }}</span>
      </BaseAlert>
      <BaseAlert
        v-else-if="shown === 'back'"
        role="none"
        tone="success"
        :title="t('pwa.offline.back')"
      />
      <BaseAlert v-else-if="shown === 'update'" role="none" :title="t('pwa.update.title')">
        <template v-if="version" #default>{{ t("pwa.update.version", { version }) }}</template>
        <template #actions>
          <BaseButton :loading="updating" @click="askToUpdate()">
            {{ t("pwa.update.action") }}
          </BaseButton>
        </template>
      </BaseAlert>
      <BaseAlert
        v-else
        role="none"
        :title="t('pwa.install.suggest')"
        dismissible
        :dismiss-label="t('pwa.install.close')"
        @close="suggesting = false"
      >
        {{ t("pwa.install.suggestBody") }}
        <template #actions>
          <BaseButton variant="secondary" @click="install">
            {{ t("pwa.install.action") }}
          </BaseButton>
        </template>
      </BaseAlert>
    </div>
  </div>
  <ConfirmSheet
    v-if="asking"
    danger
    :title="t('pwa.update.ask')"
    :body="t('pwa.update.askBody')"
    :confirm-label="t('pwa.update.action')"
    :cancel-label="t('pwa.update.later')"
    @confirm="update"
    @cancel="asking = false"
  />
</template>
