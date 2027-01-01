<script setup lang="ts">
// Un ajuste que se elige de una lista, y su hoja «Antes / Después».
import { ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import { changeSetting, type Setting, type Settings } from "../api";
import { useSettingText } from "../settingText";
import ChangeSheet from "./ChangeSheet.vue";

const props = defineProps<{
  setting: Setting;
  current: string | null;
  options: readonly string[];
  affects: string;
  /** Si no es el nombre del ajuste. */
  label?: string;
  note?: string;
  code?: boolean;
}>();
const emit = defineEmits<{ changed: [settings: Settings, name: string] }>();

const { t } = useI18n();
const text = useSettingText();
const id = useId();
const chosen = ref(props.current ?? "");
watch(
  () => props.current,
  (now) => (chosen.value = now ?? ""),
);
const asking = ref(false);

async function run(code?: string) {
  const r = await changeSetting(props.setting, chosen.value, code);
  if (r.ok) emit("changed", r.data, t(`setting.${props.setting}`));
  return r;
}
</script>

<template>
  <form class="flex flex-wrap items-end gap-3" @submit.prevent="asking = true">
    <div class="flex min-w-0 flex-1 basis-64 flex-col gap-1">
      <label :for="id" class="text-sm font-medium text-text">
        {{ label ?? t(`setting.${setting}`) }}
      </label>
      <select
        :id="id"
        v-model="chosen"
        class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
      >
        <option v-if="current === null" value="" disabled>{{ t("setting.unset") }}</option>
        <option v-for="o in options" :key="o" :value="o">{{ text(setting, o) }}</option>
      </select>
    </div>
    <BaseButton write type="submit" variant="secondary" :disabled="!chosen || chosen === current">
      {{ t("setting.change") }}
    </BaseButton>
  </form>
  <ChangeSheet
    v-if="asking"
    :title="t(`setting.${setting}`)"
    :before="text(setting, current)"
    :after="text(setting, chosen)"
    :affects="affects"
    :note="note"
    :code="code"
    :run="run"
    @done="asking = false"
    @cancel="asking = false"
  />
</template>
