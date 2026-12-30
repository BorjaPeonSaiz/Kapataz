<script setup lang="ts" generic="T">
// La contraseña y un código: lo que pide cualquier cambio del segundo factor (docs/11 §5.4).
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import FormError from "@/features/account/FormError.vue";
import { useAccessForm } from "@/features/account/useAccessForm";
import { useSessionLost } from "@/features/account/useSessionLost";
import { useSessionStore } from "@/stores/session";

const props = defineProps<{
  run: (password: string, code: string) => Promise<ApiResult<T>>;
  submit: string;
  danger?: boolean;
  /** Vale también un código de recuperación. */
  recovery?: boolean;
}>();
const emit = defineEmits<{ done: [data: T]; cancel: []; stale: [] }>();

const { t } = useI18n();
const session = useSessionStore();
const sessionLost = useSessionLost();
const { busy, waiting, message, send } = useAccessForm();

const password = ref("");
const code = ref("");
const passwordError = ref("");
const codeError = ref("");

async function submitForm() {
  passwordError.value = password.value ? "" : t("account.validation.passwordRequired");
  codeError.value = code.value.trim() ? "" : t("account.validation.codeRequired");
  if (passwordError.value || codeError.value) return;
  let result: ApiResult<T> | undefined;
  await send(async () => (result = await props.run(password.value, code.value)), {
    [PROBLEM.wrongCurrentPassword]: () =>
      (passwordError.value = t("errors.problem.wrongCurrentPassword")),
    [PROBLEM.wrongSecondFactorCode]: () => (codeError.value = t("account.code.wrong")),
    [PROBLEM.secondFactorChanged]: () => emit("stale"),
    [PROBLEM.notAuthenticated]: sessionLost,
  });
  if (result?.ok) emit("done", result.data);
}
</script>

<template>
  <form class="flex flex-col gap-4" novalidate @submit.prevent="submitForm">
    <input
      type="text"
      name="username"
      autocomplete="username"
      :value="session.user?.email"
      readonly
      hidden
    />
    <BaseField
      v-model="password"
      :label="t('account.fields.password')"
      type="password"
      autocomplete="current-password"
      required
      :error="passwordError"
    />
    <BaseField
      v-model="code"
      :label="t(recovery ? 'account.fields.anyCode' : 'account.fields.code')"
      :hint="recovery ? t('settings.security.factor.orRecovery') : undefined"
      autocomplete="one-time-code"
      :inputmode="recovery ? 'text' : 'numeric'"
      :maxlength="32"
      required
      :error="codeError"
    />
    <FormError :message="message" />
    <div class="flex flex-wrap gap-2">
      <BaseButton
        write
        type="submit"
        size="lg"
        :variant="danger ? 'danger' : 'primary'"
        :loading="busy"
        :disabled="waiting"
      >
        {{ submit }}
      </BaseButton>
      <!-- A medio enviar no se cancela: el cambio puede estar hecho, y sus códigos, sin enseñar. -->
      <BaseButton variant="ghost" size="lg" :disabled="busy" @click="emit('cancel')">
        {{ t("settings.security.cancel") }}
      </BaseButton>
    </div>
  </form>
</template>
