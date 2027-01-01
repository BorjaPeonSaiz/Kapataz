<script setup lang="ts">
// Acceso a la zona (docs/11 §12): los tres datos a la vez y un solo fallo, que no dice cuál.
import { nextTick, ref } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { enter } from "../api";
import { ended } from "../session";

const { t } = useI18n();
const router = useRouter();
document.title = `${t("entry.title")} · Kapataz`;

const email = ref("");
const password = ref("");
const code = ref("");
const failure = ref("");
const busy = ref(false);

async function submit() {
  if (busy.value) return;
  const digits = code.value.replace(/\s/g, "");
  if (!email.value.trim() || !password.value || !digits) {
    failure.value = t("entry.missing");
    return;
  }
  busy.value = true;
  failure.value = "";
  const r = await enter(email.value.trim(), password.value, digits);
  if (r.ok) {
    ended.value = false;
    // La guarda pregunta quién ha entrado antes de dejar pasar.
    await router.replace({ name: "overview" });
  }
  busy.value = false;
  if (r.ok && router.currentRoute.value.name !== "entry") {
    // El botón pulsado ya no está: el foco va al título de lo que se acaba de abrir.
    await nextTick();
    document.querySelector<HTMLElement>("h1")?.focus();
    return;
  }
  code.value = "";
  failure.value = t(!r.ok && r.offline ? "entry.offline" : "entry.failed");
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-md flex-col gap-6 p-4 pt-12">
    <h1 class="font-display text-2xl text-text">{{ t("entry.title") }}</h1>
    <BaseAlert v-if="ended && !failure" tone="warning" :title="t('entry.ended')" />
    <form class="flex flex-col gap-4" novalidate @submit.prevent="submit">
      <BaseField
        v-model="email"
        :label="t('entry.email')"
        type="email"
        inputmode="email"
        autocomplete="username"
        required
      />
      <BaseField
        v-model="password"
        :label="t('entry.password')"
        type="password"
        autocomplete="current-password"
        required
      />
      <BaseField
        v-model="code"
        :label="t('entry.code')"
        inputmode="numeric"
        autocomplete="one-time-code"
        :maxlength="10"
        required
      />
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
      <BaseButton write type="submit" size="lg" block :loading="busy">
        {{ busy ? t("entry.submitting") : t("entry.submit") }}
      </BaseButton>
    </form>
  </main>
</template>
