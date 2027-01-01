<script setup lang="ts">
// Un ajuste que es un número: lo que vale ahora, el campo y su hoja «Antes / Después».
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { changeSetting, type Setting, type Settings } from "../api";
import { useSettingText } from "../settingText";
import ChangeSheet from "./ChangeSheet.vue";

const props = defineProps<{
  setting: Setting;
  current: number;
  affects: string;
  /** El número escrito, o nulo si no vale; `invalid` dice por qué. */
  parse: (text: string) => number | null;
  invalid: string;
  /** Subirlo pide el código (K22). */
  raiseNeedsCode?: boolean;
}>();
const emit = defineEmits<{ changed: [settings: Settings, name: string] }>();

const { t } = useI18n();
const text = useSettingText();
const typed = ref("");
const error = ref("");
const next = ref<number | null>(null);

function ask() {
  const value = props.parse(typed.value);
  error.value = value === null ? props.invalid : value === props.current ? t("setting.same") : "";
  if (!error.value) next.value = value;
}

async function run(code?: string) {
  const r = await changeSetting(props.setting, String(next.value), code);
  if (r.ok) emit("changed", r.data, t(`setting.${props.setting}`));
  return r;
}
function done() {
  next.value = null;
  typed.value = "";
}
</script>

<template>
  <form class="flex flex-wrap items-start gap-3" novalidate @submit.prevent="ask">
    <BaseField
      v-model="typed"
      class="min-w-0 flex-1 basis-64"
      :label="t(`setting.${setting}`)"
      :hint="t('setting.current', { value: text(setting, String(current)) })"
      :error="error"
      inputmode="numeric"
      autocomplete="off"
    />
    <BaseButton write type="submit" variant="secondary" class="sm:mt-6">
      {{ t("setting.change") }}
    </BaseButton>
  </form>
  <ChangeSheet
    v-if="next !== null"
    :title="t(`setting.${setting}`)"
    :before="text(setting, String(current))"
    :after="text(setting, String(next))"
    :affects="affects"
    :code="raiseNeedsCode && next > current"
    :run="run"
    @done="done"
    @cancel="next = null"
  />
</template>
