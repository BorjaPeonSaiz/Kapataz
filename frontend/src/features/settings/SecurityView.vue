<script setup lang="ts">
// Seguridad de la cuenta (docs/11 §4 y §5): por ahora, cambiar la contraseña. El segundo factor y
// las sesiones abiertas llegan en la fase 4.
import { ref } from "vue";
import { RouterLink, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { PROBLEM } from "@/api/problem";
import { sessionEnded } from "@/features/account/accessState";
import { changePassword } from "@/features/account/api";
import FormError from "@/features/account/FormError.vue";
import { useAccessForm } from "@/features/account/useAccessForm";
import { useSessionStore } from "@/stores/session";

const { t } = useI18n();
const router = useRouter();
const session = useSessionStore();
const { busy, waiting, message, send } = useAccessForm();

const current = ref("");
const next = ref("");
const currentError = ref("");
const nextError = ref("");
const changed = ref(false);

/** La sesión se cerró desde otro dispositivo, o ha caducado. */
function backToLogin() {
  session.clear();
  sessionEnded.value = true;
  void router.replace({ name: "login" });
}

async function submit() {
  currentError.value = current.value ? "" : t("account.validation.currentPasswordRequired");
  nextError.value = next.value ? "" : t("account.validation.newPasswordRequired");
  if (currentError.value || nextError.value) return;
  changed.value = false;
  changed.value = await send(() => changePassword(current.value, next.value), {
    [PROBLEM.wrongCurrentPassword]: () =>
      (currentError.value = t("errors.problem.wrongCurrentPassword")),
    [PROBLEM.weakPassword]: () => (nextError.value = t("errors.problem.weakPassword")),
    [PROBLEM.notAuthenticated]: backToLogin,
  });
  if (changed.value) current.value = next.value = "";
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
        <BaseButton type="submit" size="lg" :loading="busy" :disabled="waiting">
          {{
            busy
              ? t("settings.security.password.submitting")
              : t("settings.security.password.submit")
          }}
        </BaseButton>
      </form>
    </section>
  </main>
</template>
