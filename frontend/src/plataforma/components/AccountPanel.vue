<script setup lang="ts">
// La ficha de una cuenta: su gasto del mes y su límite de IA (RF-SA-03). Del cliente solo se ve el
// email (RF-SA-05). Si el cambio sube el límite lo decide el servidor, que es quien pide el código.
import { computed, onMounted, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import { changeAccountLimit, type Account } from "../api";
import { formatDollars, formatInstant } from "@/lib/format";
import { formatTokens, parseTokens } from "../format";
import ChangeSheet from "./ChangeSheet.vue";

const props = defineProps<{ account: Account; platformLimit: number }>();
const emit = defineEmits<{ changed: [name: string]; close: [] }>();

const { t } = useI18n();
const titleId = useId();
const heading = ref<HTMLElement | null>(null);
onMounted(() => heading.value?.focus());

const tokens = (value: number) => t("value.tokens", { value: formatTokens(value) });
const platformText = computed(() =>
  t("accounts.platformLimit", { value: tokens(props.platformLimit) }),
);
const limitText = (own: number | null) => (own === null ? platformText.value : tokens(own));
const current = computed(() => (props.account.has_own_limit ? props.account.limit_tokens : null));

const choice = ref<"platform" | "own">(props.account.has_own_limit ? "own" : "platform");
const typed = ref("");
const error = ref("");
watch(choice, () => (error.value = ""));
const asking = ref(false);
const next = ref<number | null>(null);

function ask() {
  const value = choice.value === "own" ? parseTokens(typed.value) : null;
  if (choice.value === "own" && value === null) error.value = t("accounts.invalidLimit");
  else error.value = value === current.value ? t("setting.same") : "";
  if (error.value) return;
  next.value = value;
  asking.value = true;
}
const run = (code?: string) => changeAccountLimit(props.account.id, next.value, code);
</script>

<template>
  <section
    :aria-labelledby="titleId"
    class="flex flex-col gap-4 rounded-lg border border-border bg-surface p-4"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2
        :id="titleId"
        ref="heading"
        tabindex="-1"
        class="min-w-0 break-all font-display text-xl text-text outline-none"
      >
        {{ account.email }}
      </h2>
      <BaseButton variant="ghost" @click="emit('close')">{{ t("accounts.close") }}</BaseButton>
    </div>
    <dl class="grid gap-3 sm:grid-cols-2">
      <div>
        <dt class="text-sm text-muted">{{ t("accounts.kind") }}</dt>
        <dd>{{ t(`accounts.${account.kind}`) }}</dd>
      </div>
      <div>
        <dt class="text-sm text-muted">{{ t("accounts.created") }}</dt>
        <dd>{{ formatInstant(account.created_at) }}</dd>
      </div>
      <div>
        <dt class="text-sm text-muted">{{ t("accounts.usage") }}</dt>
        <dd class="num">
          {{ t("accounts.usageValue", { percent: account.cost.percent_used }) }} ·
          {{
            t("overview.tokens", {
              used: formatTokens(account.cost.tokens),
              limit: formatTokens(account.limit_tokens),
            })
          }}
        </dd>
      </div>
      <div>
        <dt class="text-sm text-muted">{{ t("accounts.cost") }}</dt>
        <dd class="num">
          {{
            account.cost.models_without_price.length
              ? t("accounts.atLeast", { cost: formatDollars(account.cost.dollars) })
              : formatDollars(account.cost.dollars)
          }}
        </dd>
        <dd v-if="account.cost.models_without_price.length" class="text-sm text-muted">
          {{ t("accounts.unpriced", { models: account.cost.models_without_price.join(", ") }) }}
        </dd>
      </div>
      <div class="sm:col-span-2">
        <dt class="text-sm text-muted">{{ t("accounts.id") }}</dt>
        <dd class="break-all text-sm">{{ account.id }}</dd>
      </div>
    </dl>
    <form class="flex flex-col gap-3" novalidate @submit.prevent="ask">
      <fieldset class="flex flex-col">
        <legend class="font-semibold text-text">{{ t("accounts.limitLegend") }}</legend>
        <label class="flex min-h-11 cursor-pointer items-center gap-3">
          <input
            v-model="choice"
            type="radio"
            value="platform"
            :name="titleId"
            class="focus-ring h-5 w-5 shrink-0"
          />
          {{ platformText }}
        </label>
        <label class="flex min-h-11 cursor-pointer items-center gap-3">
          <input
            v-model="choice"
            type="radio"
            value="own"
            :name="titleId"
            class="focus-ring h-5 w-5 shrink-0"
          />
          {{ t("accounts.own") }}
        </label>
      </fieldset>
      <BaseField
        v-if="choice === 'own'"
        v-model="typed"
        :label="t('accounts.ownField')"
        :hint="current === null ? undefined : t('setting.current', { value: limitText(current) })"
        :error="error"
        inputmode="numeric"
        autocomplete="off"
      />
      <p v-else-if="error" role="alert" class="text-sm text-danger">{{ error }}</p>
      <BaseButton write type="submit" variant="secondary" class="self-start">
        {{ t("accounts.next") }}
      </BaseButton>
    </form>
    <ChangeSheet
      v-if="asking"
      :title="t('accounts.limitTitle', { email: account.email })"
      :before="limitText(current)"
      :after="limitText(next)"
      :affects="t('affects.one')"
      :run="run"
      @done="emit('changed', t('accounts.limitDone', { email: account.email }))"
      @cancel="asking = false"
    />
  </section>
</template>
