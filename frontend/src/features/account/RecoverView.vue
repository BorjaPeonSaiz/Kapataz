<script setup lang="ts">
// Pedir un enlace para elegir otra contraseña (docs/11 §5.1). Responde siempre lo mismo: no dice si
// ese correo tiene cuenta (F-03).
import { ref } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { PROBLEM } from "@/api/problem";
import { typedEmail as email } from "./accessState";
import { requestPasswordReset } from "./api";
import FormDone from "./FormDone.vue";
import FormError from "./FormError.vue";
import { useAccessForm } from "./useAccessForm";
import { useHold } from "./useHold";

const RESEND_WAIT_SECONDS = 60;

const { t } = useI18n();
const { busy, waiting, message, send } = useAccessForm();
const { held: resendHeld, hold: holdResend } = useHold();

const emailError = ref("");
const sentTo = ref("");

async function request(address: string) {
  const ok = await send(() => requestPasswordReset(address), {
    [PROBLEM.invalidEmail]: () => (emailError.value = t("errors.problem.invalidEmail")),
  });
  if (!ok) return;
  sentTo.value = address;
  holdResend(RESEND_WAIT_SECONDS);
}

async function submit() {
  const address = email.value.trim();
  emailError.value = address ? "" : t("account.validation.emailRequired");
  if (address) await request(address);
}
</script>

<template>
  <h1 class="mb-6 text-xl">{{ t("account.recover.title") }}</h1>
  <div v-if="sentTo" class="flex flex-col gap-4">
    <FormDone :message="t('account.recover.done')" />
    <p class="text-sm text-muted">{{ t("account.recover.notArrived") }}</p>
    <FormError :message="message" />
    <BaseButton
      write
      variant="secondary"
      block
      :loading="busy"
      :disabled="resendHeld || waiting"
      @click="request(sentTo)"
    >
      {{ t("account.recover.resend") }}
    </BaseButton>
  </div>
  <form v-else class="flex flex-col gap-4" novalidate @submit.prevent="submit">
    <p class="text-text">{{ t("account.recover.intro") }}</p>
    <BaseField
      v-model="email"
      :label="t('account.fields.email')"
      type="email"
      autocomplete="email"
      inputmode="email"
      required
      :error="emailError"
    />
    <FormError :message="message" />
    <BaseButton write type="submit" size="lg" block :loading="busy" :disabled="waiting">
      {{ busy ? t("account.recover.submitting") : t("account.recover.submit") }}
    </BaseButton>
  </form>
  <p class="mt-6 text-sm">
    <RouterLink :to="{ name: 'login' }" class="inline-flex min-h-11 items-center font-medium">
      {{ t("account.recover.goLogin") }}
    </RouterLink>
  </p>
</template>
