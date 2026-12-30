<script setup lang="ts">
// Registro (docs/11 §5.2). Con el registro cerrado se dice arriba y la respuesta sigue siendo la
// misma para todos: no revela qué correos están habilitados (F-03).
import { onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { PROBLEM } from "@/api/problem";
import { typedEmail as email } from "./accessState";
import { getRegistration, register } from "./api";
import FormDone from "./FormDone.vue";
import FormError from "./FormError.vue";
import { useAccessForm } from "./useAccessForm";

const { t } = useI18n();
const { busy, waiting, message, send } = useAccessForm();

const password = ref("");
const emailError = ref("");
const passwordError = ref("");
const closed = ref(false);
const done = ref(false);

// Si no se puede saber, no se dice nada: registrarse funciona igual.
onMounted(async () => {
  const r = await getRegistration();
  closed.value = r.ok && !r.data.open;
});

async function submit() {
  const address = email.value.trim();
  emailError.value = address ? "" : t("account.validation.emailRequired");
  passwordError.value = password.value ? "" : t("account.validation.passwordRequired");
  if (emailError.value || passwordError.value) return;
  done.value = await send(() => register(address, password.value), {
    [PROBLEM.invalidEmail]: () => (emailError.value = t("errors.problem.invalidEmail")),
    [PROBLEM.weakPassword]: () => (passwordError.value = t("errors.problem.weakPassword")),
  });
}
</script>

<template>
  <h1 class="mb-6 text-xl">{{ t("account.register.title") }}</h1>
  <BaseAlert
    v-if="closed"
    tone="warning"
    class="mb-6"
    :title="t('account.register.closed.title')"
    data-testid="registration-closed"
  >
    {{ t("account.register.closed.body") }}
  </BaseAlert>
  <FormDone
    v-if="done"
    :message="t(closed ? 'account.register.doneClosed' : 'account.register.done')"
  />
  <form v-else class="flex flex-col gap-4" novalidate @submit.prevent="submit">
    <BaseField
      v-model="email"
      :label="t('account.fields.email')"
      type="email"
      autocomplete="email"
      inputmode="email"
      required
      :error="emailError"
    />
    <BaseField
      v-model="password"
      :label="t('account.fields.password')"
      type="password"
      autocomplete="new-password"
      required
      :hint="t('account.passwordHint')"
      :error="passwordError"
    />
    <FormError :message="message" />
    <BaseButton write type="submit" size="lg" block :loading="busy" :disabled="waiting">
      {{ busy ? t("account.register.submitting") : t("account.register.submit") }}
    </BaseButton>
  </form>
  <p class="mt-6 text-sm text-muted">
    {{ t("account.register.haveAccount") }}
    <RouterLink :to="{ name: 'login' }" class="inline-flex min-h-11 items-center font-medium">
      {{ t("account.register.goLogin") }}
    </RouterLink>
  </p>
</template>
