<script setup lang="ts">
// Crear una cuenta de cortesía (RF-SA-04). La contraseña la pone y la entrega el superadministrador.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { createCourtesyAccount } from "../api";
import ChangeSheet from "./ChangeSheet.vue";

const emit = defineEmits<{ created: [name: string] }>();
const { t } = useI18n();

const email = ref("");
const password = ref("");
const error = ref("");
const asking = ref(false);

function ask() {
  error.value = email.value.trim() && password.value ? "" : t("accounts.createFields");
  asking.value = !error.value;
}
const run = (code?: string) =>
  createCourtesyAccount(email.value.trim(), password.value, code ?? "");
function done() {
  emit("created", t("accounts.createDone", { email: email.value.trim() }));
  asking.value = false;
  email.value = password.value = "";
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <h2 class="font-display text-xl text-text">{{ t("accounts.create") }}</h2>
    <p class="text-sm text-muted">{{ t("accounts.createHint") }}</p>
    <form class="flex flex-col gap-3" novalidate @submit.prevent="ask">
      <BaseField
        v-model="email"
        :label="t('accounts.email')"
        type="email"
        inputmode="email"
        autocomplete="off"
        required
      />
      <BaseField
        v-model="password"
        :label="t('accounts.password')"
        :hint="t('accounts.passwordHint')"
        :error="error"
        type="password"
        autocomplete="new-password"
        required
      />
      <BaseButton write type="submit" variant="secondary" class="self-start">
        {{ t("accounts.create") }}
      </BaseButton>
    </form>
    <ChangeSheet
      v-if="asking"
      :title="t('accounts.createTitle', { email: email.trim() })"
      :before="t('accounts.createBefore')"
      :after="t('accounts.createAfter')"
      :affects="t('affects.none')"
      code
      :run="run"
      @done="done"
      @cancel="asking = false"
    />
  </section>
</template>
