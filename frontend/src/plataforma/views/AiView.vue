<script setup lang="ts">
// IA: modelo, esfuerzo por ruta y límites (RF-SA-02 y RF-SA-03, ADR-005 y ADR-031).
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDate, formatDollars, formatInstant } from "@/lib/format";
import { revertModel, type Settings } from "../api";
import ActivateModel from "../components/ActivateModel.vue";
import ChangeSheet from "../components/ChangeSheet.vue";
import ChoiceSetting from "../components/ChoiceSetting.vue";
import NumberSetting from "../components/NumberSetting.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { parseTokens } from "../format";
import { useSettings } from "../useLoaded";

const EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;
const ROUTES = ["effort_chat", "effort_classification", "effort_extraction"] as const;
const LIMITS = [
  { setting: "ai_account_token_limit", affects: "affects.noOwnLimit" },
  { setting: "ai_global_token_limit", affects: "affects.all" },
] as const;

const { t } = useI18n();
const { data, state, load } = useSettings();
const done = ref("");
const reverting = ref(false);
const screen = ref<InstanceType<typeof ZoneScreen> | null>(null);

const affects = (key: string) => {
  const count = data.value?.accounts ?? 0;
  return t(key, { count }, count);
};
const models = computed(() => data.value?.settings.allowed_models.map((m) => m.name) ?? []);

function update(settings: Settings, text: string) {
  if (data.value) data.value = { ...data.value, settings };
  done.value = text;
}
const changed = (settings: Settings, name: string) => update(settings, t("setting.done", { name }));

async function revert(code?: string) {
  const r = await revertModel(code ?? "");
  if (r.ok) update(r.data, t("ai.reverted", { model: r.data.claude_model ?? "" }));
  return r;
}
async function reverted() {
  reverting.value = false;
  // El botón que abrió la hoja ya no está.
  await nextTick();
  screen.value?.focusTitle();
}
</script>

<template>
  <ZoneScreen
    ref="screen"
    :title="t('ai.title')"
    :ready="!!data"
    :state="state"
    :done="done"
    @retry="load"
  >
    <template v-if="data">
      <section class="flex flex-col gap-4">
        <h2 class="font-display text-xl text-text">{{ t("ai.model") }}</h2>
        <div>
          <p class="break-words text-lg font-semibold text-text" data-testid="model">
            {{ data.settings.claude_model ?? t("ai.none") }}
          </p>
          <p class="text-sm text-muted">
            {{
              data.settings.models_checked_at
                ? t("ai.checked", { date: formatInstant(data.settings.models_checked_at) })
                : t("ai.neverChecked")
            }}
          </p>
        </div>
        <BaseAlert
          v-if="data.settings.opus_to_review"
          quiet
          :title="t('ai.opus', { model: data.settings.opus_to_review })"
        >
          {{ t("ai.opusSince", { date: formatDate(data.settings.opus_released_at) }) }}
        </BaseAlert>
        <ChoiceSetting
          v-if="models.some((m) => m !== data!.settings.claude_model)"
          setting="claude_model"
          :label="t('ai.use')"
          :current="data.settings.claude_model"
          :options="models"
          :affects="affects('affects.all')"
          :note="t('ai.evaluate')"
          code
          @changed="changed"
        />
        <BaseButton
          v-if="data.settings.previous_claude_model"
          write
          variant="secondary"
          class="self-start"
          @click="reverting = true"
        >
          {{ t("ai.revert", { model: data.settings.previous_claude_model }) }}
        </BaseButton>
        <div v-if="data.settings.allowed_models.length">
          <h3 class="font-semibold text-text">{{ t("ai.allowed") }}</h3>
          <ul class="flex flex-col gap-2">
            <li v-for="m in data.settings.allowed_models" :key="m.name">
              <span class="break-words font-medium">{{ m.name }}</span>
              <span v-if="m.name === data.settings.claude_model" class="text-muted">
                ({{ t("ai.inUse") }})
              </span>
              <span class="num block text-sm text-muted">
                {{ t("ai.input") }} {{ formatDollars(m.prices.input) }} · {{ t("ai.output") }}
                {{ formatDollars(m.prices.output) }} · {{ t("ai.cache_creation") }}
                {{ formatDollars(m.prices.cache_creation) }} · {{ t("ai.cache_read") }}
                {{ formatDollars(m.prices.cache_read) }}
              </span>
            </li>
          </ul>
        </div>
        <ActivateModel
          :settings="data.settings"
          :affects="affects('affects.all')"
          @activated="update"
        />
      </section>
      <section class="flex flex-col gap-4">
        <h2 class="font-display text-xl text-text">{{ t("ai.effort") }}</h2>
        <p class="text-sm text-muted">{{ t("ai.effortHint") }}</p>
        <ChoiceSetting
          v-for="route in ROUTES"
          :key="route"
          :setting="route"
          :current="data.settings[route]"
          :options="EFFORTS"
          :affects="affects('affects.all')"
          @changed="changed"
        />
      </section>
      <section class="flex flex-col gap-4">
        <h2 class="font-display text-xl text-text">{{ t("ai.limits") }}</h2>
        <p class="text-sm text-muted">{{ t("ai.limitsHint") }}</p>
        <NumberSetting
          v-for="l in LIMITS"
          :key="l.setting"
          :setting="l.setting"
          :current="data.settings[l.setting]"
          :affects="affects(l.affects)"
          :parse="parseTokens"
          :invalid="t('ai.invalidLimit')"
          raise-needs-code
          @changed="changed"
        />
      </section>
      <ChangeSheet
        v-if="reverting"
        :title="t('ai.revertTitle')"
        :before="data.settings.claude_model ?? t('setting.unset')"
        :after="data.settings.previous_claude_model ?? t('setting.unset')"
        :affects="affects('affects.all')"
        :note="`${t('ai.revertNote')} ${t('ai.evaluate')}`"
        code
        :run="revert"
        @done="reverted"
        @cancel="reverting = false"
      />
    </template>
  </ZoneScreen>
</template>
