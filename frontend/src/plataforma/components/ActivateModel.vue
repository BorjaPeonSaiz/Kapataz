<script setup lang="ts">
// Activar un modelo nuevo (RF-SA-02, ADR-005): sus precios, haber mirado su retención y el código.
import { reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { activateModel, type Prices, type Settings } from "../api";
import { parsePrice } from "../format";
import ChangeSheet from "./ChangeSheet.vue";

const props = defineProps<{ settings: Settings; affects: string }>();
const emit = defineEmits<{ activated: [settings: Settings, done: string] }>();
const { t } = useI18n();

const PRICES = ["input", "output", "cache_creation", "cache_read"] as const;
const PRICING_URL = "https://platform.claude.com/docs/en/about-claude/pricing";
const RETENTION_URL = "https://platform.claude.com/docs/en/manage-claude/api-and-data-retention";

const name = ref(props.settings.opus_to_review ?? "");
const typed = reactive<Prices>({ input: "", output: "", cache_creation: "", cache_read: "" });
const errors = reactive<Record<string, string>>({});
const prices = ref<Prices | null>(null);
const reviewed = ref(false);

function ask() {
  name.value = name.value.trim();
  errors.name = /^[a-z0-9][a-z0-9.-]{0,99}$/.test(name.value) ? "" : t("ai.invalidName");
  const parsed: Partial<Prices> = {};
  for (const p of PRICES) {
    const value = parsePrice(typed[p]);
    errors[p] = value === null ? t("ai.invalidPrice") : "";
    if (value !== null) parsed[p] = value;
  }
  if (Object.values(errors).some(Boolean)) return;
  reviewed.value = false;
  prices.value = parsed as Prices;
}

async function run(code?: string) {
  const r = await activateModel(name.value, prices.value!, reviewed.value, code ?? "");
  if (r.ok) emit("activated", r.data, t("ai.activated", { model: name.value }));
  return r;
}
function done() {
  prices.value = null;
  name.value = "";
  for (const p of PRICES) typed[p] = "";
}
</script>

<template>
  <form class="flex flex-col gap-3" novalidate @submit.prevent="ask">
    <h3 class="font-semibold text-text">{{ t("ai.activate") }}</h3>
    <p class="text-sm text-muted">{{ t("ai.activateHint") }}</p>
    <p class="flex flex-wrap gap-x-4">
      <a
        v-for="(url, key) in { pricesLink: PRICING_URL, retentionLink: RETENTION_URL }"
        :key="key"
        :href="url"
        target="_blank"
        rel="noopener noreferrer"
        class="focus-ring inline-flex min-h-11 items-center"
      >
        {{ t(`ai.${key}`) }}
      </a>
    </p>
    <BaseField
      v-model="name"
      :label="t('ai.name')"
      :error="errors.name"
      autocomplete="off"
      :maxlength="100"
      required
    />
    <fieldset>
      <legend class="mb-2 text-sm font-medium text-text">{{ t("ai.prices") }}</legend>
      <div class="grid gap-3 sm:grid-cols-2">
        <BaseField
          v-for="p in PRICES"
          :key="p"
          v-model="typed[p]"
          :label="t(`ai.${p}`)"
          :error="errors[p]"
          inputmode="decimal"
          autocomplete="off"
          required
        />
      </div>
    </fieldset>
    <BaseButton write type="submit" variant="secondary" class="self-start">
      {{ t("ai.activateNext") }}
    </BaseButton>
  </form>
  <ChangeSheet
    v-if="prices"
    :title="t('ai.activateTitle', { model: name })"
    :before="settings.claude_model ?? t('setting.unset')"
    :after="name"
    :affects="affects"
    :note="t('ai.evaluate')"
    :blocked="reviewed ? undefined : t('problem.modelNotReviewed')"
    code
    :run="run"
    @done="done"
    @cancel="prices = null"
  >
    <label class="flex min-h-11 cursor-pointer items-center gap-3">
      <input v-model="reviewed" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
      {{ t("ai.reviewed") }}
    </label>
  </ChangeSheet>
</template>
