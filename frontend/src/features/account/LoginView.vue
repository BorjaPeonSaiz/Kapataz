<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter, RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { useSessionStore } from "@/stores/session";
import { passwordWasReset, sessionEnded, takePlace, typedEmail as email } from "./accessState";
import { logIn, type LoginStep } from "./api";
import CodeStep from "./CodeStep.vue";
import FormDone from "./FormDone.vue";
import FormError from "./FormError.vue";
import { useAccessForm } from "./useAccessForm";

const { t } = useI18n();
const router = useRouter();
const session = useSessionStore();
const { busy, waiting, message, send } = useAccessForm({ offerRecovery: true });

const password = ref("");
const emailError = ref("");
const passwordError = ref("");
const form = ref<HTMLFormElement>();
/** La contraseña es buena y falta el código (docs/11 §5.4). */
const askingCode = ref(false);
const codeExpired = ref(false);
/** Los códigos de recuperación que quedan, si se acaba de entrar con uno. */
const codesLeft = ref<number | null>(null);

// Un cierre de sesión que el servidor no llegó a confirmar se termina aquí (S10-22).
const revoking = ref(false);
async function finishLogout() {
  if (!session.logoutPending || revoking.value || busy.value || askingCode.value) return;
  revoking.value = true;
  await session.revoke();
  revoking.value = false;
}
onMounted(() => window.addEventListener("online", finishLogout));
onBeforeUnmount(() => {
  window.removeEventListener("online", finishLogout);
  passwordWasReset.value = sessionEnded.value = false;
});

async function submit() {
  // Si el cierre respondiera después, se llevaría la sesión nueva (S10-51).
  if (revoking.value) return;
  const address = email.value.trim();
  emailError.value = address ? "" : t("account.validation.emailRequired");
  passwordError.value = password.value ? "" : t("account.validation.passwordRequired");
  if (emailError.value || passwordError.value) return;

  codeExpired.value = false;
  let step: LoginStep = "entered";
  const ok = await send(async () => {
    const r = await logIn(address, password.value);
    if (r.ok) step = r.data;
    if (r.ok && r.data !== "code") await enter();
    return r;
  });
  if (!ok) return;
  if (step === "entered") return goOn();
  password.value = "";
  askingCode.value = true;
}

async function enter() {
  // La cookie ya es la de esta sesión: no queda otra que cerrar.
  session.setLogoutPending(false);
  await session.fetchMe();
}

/** Al chat, o a la página en la que se perdió la sesión (docs/11 §5.5). */
async function goOn() {
  email.value = "";
  await router.replace(takePlace(session.user?.user_id) ?? { name: "chat" });
}

async function enteredWithCode(left: number | null) {
  await enter();
  if (left === null) return goOn();
  codesLeft.value = left;
}

async function restart(expired: boolean) {
  askingCode.value = false;
  codeExpired.value = expired;
  // El botón que se pulsó ya no está, y lo que falta es la contraseña.
  await nextTick();
  form.value?.querySelector<HTMLElement>("input[type='password']")?.focus();
}
</script>

<template>
  <div v-if="codesLeft !== null" class="flex flex-col gap-4">
    <FormDone :message="t('account.code.left', { count: codesLeft }, codesLeft)" />
    <BaseButton size="lg" block @click="goOn">{{ t("account.code.continue") }}</BaseButton>
  </div>
  <CodeStep v-else-if="askingCode" @entered="enteredWithCode" @restart="restart" />
  <template v-else>
    <h1 class="mb-6 text-xl">{{ t("account.login.title") }}</h1>
    <BaseAlert
      v-if="session.logoutPending"
      tone="warning"
      class="mb-6"
      :title="t('logoutPending.title')"
      data-testid="logout-pending"
    >
      {{ t("logoutPending.body") }}
      <template #actions>
        <BaseButton write variant="secondary" :loading="revoking" @click="finishLogout">
          {{ t("logoutPending.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <p v-if="passwordWasReset" role="status" class="mb-6 rounded-md bg-success-bg p-3 text-success">
      {{ t("account.login.passwordWasReset") }}
    </p>
    <p v-else-if="codeExpired" role="alert" class="mb-6 rounded-md bg-warning-bg p-3 text-warning">
      {{ t("errors.problem.secondFactorExpired") }}
    </p>
    <p
      v-else-if="sessionEnded"
      role="status"
      class="mb-6 rounded-md bg-warning-bg p-3 text-warning"
    >
      {{ t("errors.problem.notAuthenticated") }}
    </p>
    <form ref="form" class="flex flex-col gap-4" novalidate @submit.prevent="submit">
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
        autocomplete="current-password"
        required
        :error="passwordError"
      />
      <FormError :message="message" />
      <BaseButton
        write
        type="submit"
        size="lg"
        block
        :loading="busy"
        :disabled="waiting || revoking"
      >
        {{ busy ? t("account.login.submitting") : t("account.login.submit") }}
      </BaseButton>
    </form>
    <p class="mt-4 text-sm">
      <RouterLink :to="{ name: 'recover' }" class="inline-flex min-h-11 items-center font-medium">
        {{ t("account.login.forgot") }}
      </RouterLink>
    </p>
    <p class="text-sm text-muted">
      {{ t("account.login.noAccount") }}
      <RouterLink :to="{ name: 'register' }" class="inline-flex min-h-11 items-center font-medium">
        {{ t("account.login.goRegister") }}
      </RouterLink>
    </p>
  </template>
</template>
