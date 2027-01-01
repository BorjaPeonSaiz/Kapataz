<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterView, useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { navigation, spaceChanged } from "@/api/space";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { rememberPlace, sessionEnded } from "@/features/account/accessState";
import AiNoticeSheet from "@/features/aiNotice/AiNoticeSheet.vue";
import DemoBand from "@/features/demo/DemoBand.vue";
import AppNotices from "@/features/pwa/AppNotices.vue";
import OfflineStart from "@/features/pwa/OfflineStart.vue";
import { keepSupportLoaded } from "@/api/support";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { isLogoutElsewhere, useSessionStore } from "@/stores/session";
import AppHeader from "./AppHeader.vue";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const aiNotice = useAiNoticeStore();

// Al cerrar sesión en otra ventana, esta no puede seguir enseñando la cuenta (T-03). La pantalla se
// quita antes de recargar: así ningún editor pregunta si se quiere salir.
const closedElsewhere = ref(false);
async function onStorage(event: StorageEvent) {
  if (!isLogoutElsewhere(event) || !session.user) return;
  closedElsewhere.value = true;
  session.clear();
  await nextTick();
  navigation.reload("/acceso");
}
onMounted(() => window.addEventListener("storage", onStorage));
keepSupportLoaded();
onBeforeUnmount(() => window.removeEventListener("storage", onStorage));

// Solo las pantallas con sesión llevan cabecera; el acceso no.
const needsSession = computed(() => route.meta.requiresAuth === true);
// Abierta sin conexión no se sabe quién es, y ninguna pantalla con sesión tendría qué enseñar.
// Sigue así hasta que hay usuario: si al volver la red ya no hay sesión, tampoco asoma ninguna de
// camino al acceso.
const openedOffline = ref(false);
watch(
  () => [session.unreachable, session.user] as const,
  ([unreachable, user]) => {
    if (unreachable) openedOffline.value = true;
    else if (user) openedOffline.value = false;
  },
  { immediate: true, flush: "sync" },
);
const offlineStart = computed(() => needsSession.value && !session.user && openedOffline.value);
// Sin usuario no se enseña ninguna pantalla de la cuenta, ni siquiera de camino al acceso (S7-06).
const showView = computed(
  () => !closedElsewhere.value && (!needsSession.value || session.user !== null),
);
const showHeader = computed(() => needsSession.value && showView.value);

// La sesión se ha perdido con una pantalla abierta. Al quitarla antes de ir al acceso, ningún editor
// pregunta si se quiere salir. La demostración no se recuerda: se vuelve a entrar en la cuenta.
watch(
  () => session.user,
  async (user, before) => {
    if (user || !before || !needsSession.value || session.closing || closedElsewhere.value) return;
    sessionEnded.value = true;
    if (before.space === "own") rememberPlace(before.user_id, route.fullPath);
    await nextTick();
    try {
      await router.replace({ name: "login" });
    } catch {
      // El acceso no se ha podido cargar: se decide abajo.
    }
    // La pantalla ya está vacía: recargar trae el acceso de la versión que haya ahora.
    if (!session.user && route.name !== "login") navigation.reload("/acceso");
  },
  { flush: "sync" },
);

const inDemo = computed(() => showHeader.value && session.user?.space === "demo");

// Al cambiar de pantalla con el aviso de IA abierto, quien lo esperaba ya no está: aceptarlo
// después no debe enviar un mensaje ni abrir el micrófono (R10-14).
watch(
  () => route.fullPath,
  () => {
    if (aiNotice.asking) void aiNotice.decline();
  },
);

const reload = () => window.location.reload();
</script>

<template>
  <a
    href="#contenido"
    class="sr-only-focusable focus-ring left-2 top-2 z-10 rounded-full bg-surface px-4 py-2 text-text"
  >
    {{ t("app.skipToContent") }}
  </a>
  <AppNotices />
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
  <OfflineStart v-if="offlineStart" />
  <RouterView v-else-if="showView" />
  <AiNoticeSheet />
</template>
