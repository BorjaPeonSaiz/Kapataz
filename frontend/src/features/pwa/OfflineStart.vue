<script setup lang="ts">
// La app se ha abierto y no se ha podido preguntar al servidor quién es (RF-MO-03, docs/11 §11). No
// hay nada que enseñar, porque el dispositivo no guarda datos de la cuenta.
import { ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import { online } from "@/lib/online";
import { useSessionStore } from "@/stores/session";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const trying = ref(false);

async function retry() {
  if (trying.value) return;
  trying.value = true;
  await session.fetchMe();
  trying.value = false;
  // Con sesión, App.vue pasa a enseñar la pantalla pedida.
  if (!session.unreachable && !session.user && route.meta.requiresAuth) {
    await router.replace({ name: "login" });
  }
}
watch(online, (now) => {
  if (now) void retry();
});
</script>

<template>
  <main
    id="contenido"
    class="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center gap-4 px-4 py-8 sm:px-6"
    data-testid="offline-start"
  >
    <p class="font-display text-2xl font-bold text-primary">{{ t("app.name") }}</p>
    <div role="status" class="flex flex-col gap-2">
      <h1 class="font-display text-2xl text-text">
        {{ online ? t("pwa.start.unreachable") : t("pwa.offline.title") }}
      </h1>
      <p class="text-text">
        {{ online ? t("pwa.start.unreachableBody") : t("pwa.start.offline") }}
      </p>
    </div>
    <BaseButton size="lg" class="self-start" :loading="trying" @click="retry">
      {{ t("pwa.start.retry") }}
    </BaseButton>
  </main>
</template>
