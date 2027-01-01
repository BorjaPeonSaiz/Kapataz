<script setup lang="ts">
// Registro abierto o cerrado y correos habilitados (RF-SA-07, RN-13). Abrirlo exige el código y
// marcar que no queda ningún pendiente legal (plan maestro, §1.5); cerrarlo, no.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { changeSetting, type Settings } from "../api";
import AllowedEmails from "../components/AllowedEmails.vue";
import ChangeSheet from "../components/ChangeSheet.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { useSettings } from "../useLoaded";

const LEGAL = ["fiscal", "producer", "sender", "lawyer", "transfer", "payment"] as const;

const { t } = useI18n();
const { data, state, load } = useSettings();
const done = ref("");
const asking = ref(false);
const legalClosed = ref(false);
const open = computed(() => data.value?.settings.registration_open ?? false);

function ask() {
  legalClosed.value = false;
  asking.value = true;
}
let settings: Settings | null = null;
async function run(code?: string) {
  const r = await changeSetting(
    "registration_open",
    String(!open.value),
    code,
    !open.value && legalClosed.value,
  );
  if (r.ok) settings = r.data;
  return r;
}
// Al cerrarse la hoja, y no antes: con el valor nuevo enseñaría el cambio contrario.
function finish() {
  asking.value = false;
  if (!data.value || !settings) return;
  data.value = { ...data.value, settings };
  done.value = t(settings.registration_open ? "registration.opened" : "registration.closedDone");
}
</script>

<template>
  <ZoneScreen
    :title="t('registration.title')"
    :ready="!!data"
    :state="state"
    :done="done"
    @retry="load"
  >
    <template v-if="data">
      <p class="text-lg text-text" data-testid="registration-state">
        {{ t(open ? "registration.isOpen" : "registration.isClosed") }}
      </p>
      <BaseButton write variant="secondary" class="self-start" @click="ask">
        {{ t(open ? "registration.close" : "registration.open") }}
      </BaseButton>
      <AllowedEmails @done="done = $event" />
      <ChangeSheet
        v-if="asking"
        :title="t(open ? 'registration.close' : 'registration.open')"
        :before="t(open ? 'value.open' : 'value.closed')"
        :after="t(open ? 'value.closed' : 'value.open')"
        :affects="t('affects.none')"
        :code="!open"
        :blocked="open || legalClosed ? undefined : t('registration.legalMissing')"
        :run="run"
        @done="finish"
        @cancel="asking = false"
      >
        <div v-if="!open" class="flex flex-col gap-3">
          <BaseAlert
            v-if="!data.settings.support_email"
            quiet
            tone="warning"
            :title="t('registration.noSupport')"
          >
            {{ t("registration.noSupportBody") }}
          </BaseAlert>
          <p>{{ t("registration.legal") }}</p>
          <ul class="list-disc pl-5 text-sm">
            <li v-for="item in LEGAL" :key="item">{{ t(`registration.legalItems.${item}`) }}</li>
          </ul>
          <label class="flex min-h-11 cursor-pointer items-center gap-3">
            <input v-model="legalClosed" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
            {{ t("registration.legalClosed") }}
          </label>
        </div>
      </ChangeSheet>
    </template>
  </ZoneScreen>
</template>
