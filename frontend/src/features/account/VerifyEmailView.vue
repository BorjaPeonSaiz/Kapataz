<script setup lang="ts">
// Confirmar el correo (docs/11 §5.2). Pide la contraseña del registro: quien abre por error el
// enlace de otro no la conoce y no activa nada (F-02).
import { ref } from "vue";
import { useRoute, RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { PROBLEM } from "@/api/problem";
import { verifyEmail } from "./api";
import FormDone from "./FormDone.vue";
import FormError from "./FormError.vue";
import { linkToken } from "./linkToken";
import { useAccessForm } from "./useAccessForm";

const { t } = useI18n();
const { busy, waiting, message, send } = useAccessForm();

const token = linkToken(useRoute());
type State = "form" | "success" | "deadLink" | "missing";
const state = ref<State>(token ? "form" : "missing");
const password = ref("");
const passwordError = ref("");

async function submit() {
  passwordError.value = password.value ? "" : t("account.validation.passwordRequired");
  if (passwordError.value) return;
  const ok = await send(() => verifyEmail(token, password.value), {
    [PROBLEM.invalidLink]: () => (state.value = "deadLink"),
    [PROBLEM.wrongRegistrationPassword]: () =>
      (passwordError.value = t("errors.problem.wrongRegistrationPassword")),
  });
  if (ok) state.value = "success";
}
</script>

<template>
  <h1 class="mb-6 text-xl">{{ t("account.verify.title") }}</h1>
  <form v-if="state === 'form'" class="flex flex-col gap-4" novalidate @submit.prevent="submit">
    <p class="text-text">{{ t("account.verify.intro") }}</p>
    <BaseField
      v-model="password"
      :label="t('account.fields.password')"
      type="password"
      autocomplete="current-password"
      required
      :error="passwordError"
    />
    <FormError :message="message" />
    <BaseButton write type="submit" size="lg" block :loading="busy" :disabled="waiting">
      {{ busy ? t("account.verify.submitting") : t("account.verify.submit") }}
    </BaseButton>
    <p class="text-sm text-muted">
      {{ t("account.verify.forgotten") }}
      <RouterLink :to="{ name: 'register' }" class="inline-flex min-h-11 items-center font-medium">
        {{ t("account.verify.goRegister") }}
      </RouterLink>
    </p>
  </form>
  <div v-else-if="state === 'success'" class="flex flex-col gap-4">
    <FormDone :message="t('account.verify.success')" />
    <LinkButton :to="{ name: 'login' }" size="lg" block>
      {{ t("account.verify.goLogin") }}
    </LinkButton>
  </div>
  <div v-else class="flex flex-col gap-4">
    <p role="alert" class="rounded-md bg-danger-bg p-3 text-danger">
      {{ t(state === "missing" ? "account.verify.missingToken" : "account.verify.deadLink") }}
    </p>
    <LinkButton :to="{ name: 'register' }" variant="secondary" size="lg" block>
      {{ t("account.verify.goRegister") }}
    </LinkButton>
  </div>
</template>
