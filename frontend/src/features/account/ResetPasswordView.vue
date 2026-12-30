<script setup lang="ts">
// Elegir otra contraseña con el enlace del correo (docs/11 §5.1). No abre sesión: vuelve al acceso.
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { PROBLEM } from "@/api/problem";
import { useSessionStore } from "@/stores/session";
import { passwordWasReset } from "./accessState";
import { resetPassword } from "./api";
import FormError from "./FormError.vue";
import { linkToken } from "./linkToken";
import { useAccessForm } from "./useAccessForm";

const { t } = useI18n();
const router = useRouter();
const session = useSessionStore();
const { busy, waiting, message, send } = useAccessForm();

const token = linkToken(useRoute());
const password = ref("");
const passwordError = ref("");
const deadLink = ref(!token);

async function submit() {
  passwordError.value = password.value ? "" : t("account.validation.newPasswordRequired");
  if (passwordError.value) return;
  const ok = await send(() => resetPassword(token, password.value), {
    [PROBLEM.invalidLink]: () => (deadLink.value = true),
    [PROBLEM.weakPassword]: () => (passwordError.value = t("errors.problem.weakPassword")),
  });
  if (!ok) return;
  // El servidor ha cerrado las sesiones de esa cuenta. En este navegador puede haber otra abierta,
  // de otra persona, y volver al acceso sin cerrarla la escondería.
  await session.logout();
  passwordWasReset.value = true;
  await router.replace({ name: "login" });
}
</script>

<template>
  <h1 class="mb-6 text-xl">{{ t("account.reset.title") }}</h1>
  <div v-if="deadLink" class="flex flex-col gap-4">
    <p role="alert" class="rounded-md bg-danger-bg p-3 text-danger">
      {{ t("account.reset.deadLink") }}
    </p>
    <LinkButton :to="{ name: 'recover' }" size="lg" block>
      {{ t("account.reset.askAgain") }}
    </LinkButton>
  </div>
  <form v-else class="flex flex-col gap-4" novalidate @submit.prevent="submit">
    <BaseField
      v-model="password"
      :label="t('account.fields.newPassword')"
      type="password"
      autocomplete="new-password"
      required
      :hint="t('account.passwordHint')"
      :error="passwordError"
    />
    <p class="text-sm text-muted">{{ t("account.reset.closesSessions") }}</p>
    <FormError :message="message" />
    <BaseButton write type="submit" size="lg" block :loading="busy" :disabled="waiting">
      {{ busy ? t("account.reset.submitting") : t("account.reset.submit") }}
    </BaseButton>
  </form>
</template>
