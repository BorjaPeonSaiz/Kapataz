<script setup lang="ts">
// Verificación en dos pasos (RF-AC-04, docs/11 §5.4).
import { nextTick, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiFailure } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import FormError from "@/features/account/FormError.vue";
import { useSessionLost } from "@/features/account/useSessionLost";
import PasswordAndCodeForm from "./PasswordAndCodeForm.vue";
import RecoveryCodes from "./RecoveryCodes.vue";
import SecondFactorSetupSteps from "./SecondFactorSetup.vue";
import {
  disableSecondFactor,
  getSecondFactor,
  prepareSecondFactor,
  renewRecoveryCodes,
  type SecondFactor,
  type SecondFactorSetup,
} from "./securityApi";

const { t } = useI18n();
const sessionLost = useSessionLost();

const status = ref<SecondFactor | null>(null);
const failed = ref(false);
const setup = ref<SecondFactorSetup | null>(null);
const codes = ref<string[] | null>(null);
const asking = ref<"renew" | "disable" | null>(null);
const preparing = ref(false);
const error = ref("");
const done = ref("");
const section = ref<HTMLElement>();

/** El botón que se pulsó ya no está: sin esto, el foco se iría al principio de la página. */
async function focusOn(selector: "h2" | "form input:not([hidden])") {
  await nextTick();
  section.value?.querySelector<HTMLElement>(selector)?.focus();
}

async function load() {
  failed.value = false;
  const r = await getSecondFactor();
  // Si no se sabe cómo está, no se enseña cómo estaba.
  status.value = r.ok ? r.data : null;
  if (r.ok) return;
  if (r.type === PROBLEM.notAuthenticated) sessionLost();
  else failed.value = true;
}
onMounted(load);

async function prepare() {
  if (preparing.value) return;
  preparing.value = true;
  error.value = done.value = "";
  const r = await prepareSecondFactor();
  preparing.value = false;
  if (!r.ok) return explain(r);
  setup.value = r.data;
  // Antes que los campos hay que leer los pasos.
  await focusOn("h2");
}

async function explain(r: ApiFailure) {
  if (r.type === PROBLEM.notAuthenticated) return sessionLost();
  if (r.type === PROBLEM.secondFactorChanged) return stale();
  error.value = t(r.offline ? "errors.network" : problemMessageKey(r));
}

/** Se ha cambiado en otra pestaña o en otro dispositivo: se enseña cómo está ahora. */
async function stale() {
  close();
  error.value = t("errors.problem.secondFactorChanged");
  await load();
  await focusOn("h2");
}

function close() {
  setup.value = codes.value = asking.value = null;
}

function ask(what: "renew" | "disable") {
  asking.value = what;
  error.value = done.value = "";
  void focusOn("form input:not([hidden])");
}

function cancel() {
  close();
  void focusOn("h2");
}

async function finish(message: string) {
  close();
  done.value = message;
  await load();
  await focusOn("h2");
}
</script>

<template>
  <section ref="section" class="flex flex-col gap-4" aria-labelledby="security-factor">
    <h2 id="security-factor" tabindex="-1" class="font-display text-xl text-text outline-none">
      {{ t("settings.security.factor.title") }}
    </h2>
    <BaseAlert v-if="done" tone="success" :title="done" />
    <FormError :message="error" />

    <RecoveryCodes
      v-if="codes"
      :codes="codes"
      @saved="
        finish(t(asking ? 'settings.security.factor.renewed' : 'settings.security.factor.ready'))
      "
    />
    <SecondFactorSetupSteps
      v-else-if="setup"
      :setup="setup"
      @activated="codes = $event"
      @cancel="cancel"
      @stale="stale"
    />
    <template v-else-if="status?.active">
      <p class="text-text">
        {{ t("settings.security.factor.on") }}
        {{
          t(
            "settings.security.factor.left",
            { count: status.recovery_codes_left },
            status.recovery_codes_left,
          )
        }}
      </p>
      <PasswordAndCodeForm
        v-if="asking === 'renew'"
        key="renew"
        recovery
        :run="renewRecoveryCodes"
        :submit="t('settings.security.factor.renew')"
        @done="codes = $event.recovery_codes"
        @cancel="cancel"
        @stale="stale"
      />
      <PasswordAndCodeForm
        v-else-if="asking === 'disable'"
        key="disable"
        recovery
        danger
        :run="disableSecondFactor"
        :submit="t('settings.security.factor.disable')"
        @done="finish(t('settings.security.factor.disabled'))"
        @cancel="cancel"
        @stale="stale"
      />
      <div v-else class="flex flex-wrap gap-2">
        <BaseButton variant="secondary" @click="ask('renew')">
          {{ t("settings.security.factor.renew") }}
        </BaseButton>
        <BaseButton variant="secondary" @click="ask('disable')">
          {{ t("settings.security.factor.disable") }}
        </BaseButton>
      </div>
    </template>
    <template v-else-if="status">
      <p class="text-text">{{ t("settings.security.factor.off") }}</p>
      <BaseButton
        write
        class="self-start"
        variant="secondary"
        :loading="preparing"
        @click="prepare"
      >
        {{ t("settings.security.factor.start") }}
      </BaseButton>
    </template>
    <template v-else-if="failed">
      <p role="alert" class="text-text">{{ t("settings.security.factor.loadError") }}</p>
      <BaseButton class="self-start" variant="secondary" @click="load">
        {{ t("settings.usage.retry") }}
      </BaseButton>
    </template>
    <p v-else role="status" class="text-muted">{{ t("settings.security.loading") }}</p>
  </section>
</template>
