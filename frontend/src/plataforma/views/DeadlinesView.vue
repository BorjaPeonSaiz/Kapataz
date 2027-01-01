<script setup lang="ts">
// Plazos de gracia y de solo lectura (ADR-039). Valen para las cuentas que entren después (K23).
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import type { Settings } from "../api";
import NumberSetting from "../components/NumberSetting.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { useSettings } from "../useLoaded";

const { t } = useI18n();
const { data, state, load } = useSettings();
const done = ref("");

function parseDays(text: string): number | null {
  const value = /^\d{1,3}$/.test(text.trim()) ? Number(text) : 0;
  return value >= 7 && value <= 365 ? value : null;
}
function changed(settings: Settings, name: string) {
  if (data.value) data.value = { ...data.value, settings };
  done.value = t("setting.done", { name });
}
</script>

<template>
  <ZoneScreen
    :title="t('deadlines.title')"
    :ready="!!data"
    :state="state"
    :done="done"
    @retry="load"
  >
    <template v-if="data">
      <p class="text-text">{{ t("deadlines.hint") }}</p>
      <NumberSetting
        v-for="setting in ['grace_days', 'read_only_days'] as const"
        :key="setting"
        :setting="setting"
        :current="data.settings[setting]"
        :affects="t('affects.later')"
        :parse="parseDays"
        :invalid="t('deadlines.invalid')"
        @changed="changed"
      />
    </template>
  </ZoneScreen>
</template>
