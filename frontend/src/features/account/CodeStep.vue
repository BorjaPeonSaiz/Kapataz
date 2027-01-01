<script setup lang="ts">
// Segunda pantalla de la entrada: el código (docs/11 §5.4).
import { nextTick, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM } from "@/api/problem";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { logInWithCode } from "./api";
import FormError from "./FormError.vue";
import { useAccessForm } from "./useAccessForm";
import SupportText from "@/components/base/SupportText.vue";

const emit = defineEmits<{
  /** Dentro. `left`: los códigos de recuperación que quedan, si se ha usado uno. */
  entered: [left: number | null];
  /** Hay que volver a escribir la contraseña. */
  restart: [expired: boolean];
}>();

const { t } = useI18n();
const { busy, waiting, message, send } = useAccessForm();

const form = ref<HTMLFormElement>();
const code = ref("");
const codeError = ref("");
const recovery = ref(false);

// El campo es lo único que hay que hacer aquí, y así el móvil propone el código.
const focusField = () => form.value?.querySelector("input")?.focus();
onMounted(focusField);

async function switchKind() {
  recovery.value = !recovery.value;
  code.value = codeError.value = "";
  await nextTick();
  focusField();
}

async function submit() {
  codeError.value = code.value.trim() ? "" : t("account.validation.codeRequired");
  if (codeError.value) return focusField();
  let left: number | null = null;
  const ok = await send(
    async () => {
      const r = await logInWithCode(code.value);
      if (r.ok) left = r.data.recovery_codes_left;
      return r;
    },
    {
      [PROBLEM.wrongSecondFactorCode]: () => {
        codeError.value = t(recovery.value ? "account.code.wrongRecovery" : "account.code.wrong");
        code.value = "";
        focusField();
      },
      [PROBLEM.secondFactorExpired]: () => emit("restart", true),
    },
  );
  if (ok) emit("entered", left);
}
</script>

<template>
  <h1 class="mb-2 text-xl">{{ t("account.code.title") }}</h1>
  <p class="mb-6 text-muted">
    {{ t(recovery ? "account.code.introRecovery" : "account.code.intro") }}
  </p>
  <form ref="form" class="flex flex-col gap-4" novalidate @submit.prevent="submit">
    <BaseField
      :key="String(recovery)"
      v-model="code"
      :label="t(recovery ? 'account.fields.recoveryCode' : 'account.fields.code')"
      :autocomplete="recovery ? 'off' : 'one-time-code'"
      :inputmode="recovery ? 'text' : 'numeric'"
      :maxlength="32"
      required
      :error="codeError"
    />
    <FormError :message="message" />
    <BaseButton write type="submit" size="lg" block :loading="busy" :disabled="waiting">
      {{ busy ? t("account.login.submitting") : t("account.login.submit") }}
    </BaseButton>
  </form>
  <div class="mt-4 flex flex-col items-start gap-2">
    <BaseButton variant="ghost" class="-ml-6" :disabled="busy" @click="switchKind">
      {{ t(recovery ? "account.code.useApp" : "account.code.useRecovery") }}
    </BaseButton>
    <BaseButton variant="ghost" class="-ml-6" :disabled="busy" @click="emit('restart', false)">
      {{ t("account.code.back") }}
    </BaseButton>
  </div>
  <p class="mt-4 text-sm text-muted"><SupportText :text="t('account.code.locked')" /></p>
</template>
