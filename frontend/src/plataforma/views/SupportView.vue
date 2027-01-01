<script setup lang="ts">
// Dirección de soporte (RF-SA-08). Cambiarla pide el código: a ella escriben los clientes que no
// pueden entrar.
import { nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { changeSetting, type Settings } from "../api";
import ChangeSheet from "../components/ChangeSheet.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { useSettingText } from "../settingText";
import { useSettings } from "../useLoaded";

const { t } = useI18n();
const text = useSettingText();
const { data, state, load } = useSettings();
const done = ref("");
const screen = ref<InstanceType<typeof ZoneScreen> | null>(null);
const typed = ref("");
const error = ref("");
/** La dirección nueva; `null` la quita. */
const next = ref<{ email: string | null } | null>(null);

function ask() {
  const email = typed.value.trim();
  if (!email.includes("@")) error.value = t("support.invalid");
  else error.value = email === data.value?.settings.support_email ? t("setting.same") : "";
  if (!error.value) next.value = { email };
}

let settings: Settings | null = null;
async function run(code?: string) {
  const r = await changeSetting("support_email", next.value!.email, code);
  if (r.ok) settings = r.data;
  return r;
}
async function finish() {
  const removed = next.value?.email === null;
  next.value = null;
  typed.value = "";
  if (data.value && settings) data.value = { ...data.value, settings };
  done.value = t("setting.done", { name: t("setting.support_email") });
  // «Quitar», que abrió la hoja, ya no está.
  await nextTick();
  if (removed) screen.value?.focusTitle();
}
</script>

<template>
  <ZoneScreen
    ref="screen"
    :title="t('support.title')"
    :ready="!!data"
    :state="state"
    :done="done"
    @retry="load"
  >
    <template v-if="data">
      <p class="text-text">{{ t("support.hint") }}</p>
      <p class="break-words text-lg font-semibold text-text" data-testid="support-email">
        {{ data.settings.support_email ?? t("support.none") }}
      </p>
      <form class="flex flex-col gap-3" novalidate @submit.prevent="ask">
        <BaseField
          v-model="typed"
          :label="t('support.field')"
          :hint="t('support.note')"
          :error="error"
          type="email"
          inputmode="email"
          autocomplete="off"
        />
        <div class="flex flex-wrap gap-3">
          <BaseButton write type="submit" variant="secondary">{{ t("support.save") }}</BaseButton>
          <BaseButton
            v-if="data.settings.support_email"
            write
            variant="ghost"
            @click="next = { email: null }"
          >
            {{ t("support.remove") }}
          </BaseButton>
        </div>
      </form>
      <ChangeSheet
        v-if="next"
        :title="t('setting.support_email')"
        :before="text('support_email', data.settings.support_email)"
        :after="text('support_email', next.email)"
        :affects="t('support.affects')"
        :note="t('support.aiNotice')"
        code
        :run="run"
        @done="finish"
        @cancel="next = null"
      />
    </template>
  </ZoneScreen>
</template>
