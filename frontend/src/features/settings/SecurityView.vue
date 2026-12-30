<script setup lang="ts">
// Seguridad de la cuenta (docs/11 §4 y §5): contraseña, segundo factor y sesiones abiertas.
import { ref } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { PROBLEM } from "@/api/problem";
import { changePassword } from "@/features/account/api";
import FormError from "@/features/account/FormError.vue";
import { useAccessForm } from "@/features/account/useAccessForm";
import { useSessionLost } from "@/features/account/useSessionLost";
import { useTypedWork } from "@/lib/unsavedWork";
import { useSessionStore } from "@/stores/session";
import SecondFactorSection from "./SecondFactorSection.vue";
import SessionsSection from "./SessionsSection.vue";

const { t } = useI18n();
const forgetTyped = useTypedWork();
const session = useSessionStore();
const sessionLost = useSessionLost();
const { busy, waiting, message, send } = useAccessForm();

const current = ref("");
const next = ref("");
const currentError = ref("");
const nextError = ref("");
const changed = ref(false);
/** Cambiar la contraseña cierra las demás sesiones: la lista se vuelve a pedir. */
const changes = ref(0);

async function submit() {
  currentError.value = current.value ? "" : t("account.validation.currentPasswordRequired");
  nextError.value = next.value ? "" : t("account.validation.newPasswordRequired");
  if (currentError.value || nextError.value) return;
  changed.value = false;
  changed.value = await send(() => changePassword(current.value, next.value), {
    [PROBLEM.wrongCurrentPassword]: () =>
      (currentError.value = t("errors.problem.wrongCurrentPassword")),
    [PROBLEM.weakPassword]: () => (nextError.value = t("errors.problem.weakPassword")),
    [PROBLEM.notAuthenticated]: sessionLost,
  });
  if (!changed.value) return;
  current.value = next.value = "";
  forgetTyped();
  changes.value++;
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-xl flex-col gap-6 p-4 pb-10">
    <RouterLink
      :to="{ name: 'settings' }"
      class="focus-ring -ml-3 inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
    >
      ‹ {{ t("settings.title") }}
    </RouterLink>
    <h1 class="font-display text-2xl text-text">{{ t("settings.security.title") }}</h1>

    <section class="flex flex-col gap-4" aria-labelledby="security-password">
      <h2 id="security-password" class="font-display text-xl text-text">
        {{ t("settings.security.password.title") }}
      </h2>
      <BaseAlert v-if="changed" tone="success" :title="t('settings.security.password.done')">
        {{ t("settings.security.password.doneBody") }}
      </BaseAlert>
      <form class="flex flex-col gap-4" novalidate @submit.prevent="submit">
        <!-- Para que el gestor de contraseñas sepa de qué cuenta es la nueva. -->
        <input
          type="text"
          name="username"
          autocomplete="username"
          :value="session.user?.email"
          readonly
          hidden
        />
        <BaseField
          v-model="current"
          :label="t('settings.security.password.current')"
          type="password"
          autocomplete="current-password"
          required
          :error="currentError"
        />
        <BaseField
          v-model="next"
          :label="t('account.fields.newPassword')"
          type="password"
          autocomplete="new-password"
          required
          :hint="t('account.passwordHint')"
          :error="nextError"
        />
        <p class="text-sm text-muted">{{ t("settings.security.password.closesOthers") }}</p>
        <FormError :message="message" />
        <BaseButton write type="submit" size="lg" :loading="busy" :disabled="waiting">
          {{
            busy
              ? t("settings.security.password.submitting")
              : t("settings.security.password.submit")
          }}
        </BaseButton>
      </form>
    </section>

    <SecondFactorSection />
    <SessionsSection :key="changes" />
  </main>
</template>
