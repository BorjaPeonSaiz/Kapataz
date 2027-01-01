<script setup lang="ts">
// Resumen: gasto de IA frente al tope, cuentas, registro y avisos abiertos (docs/11 §12).
import { computed } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import { getOverview, getSettings, type Overview, type Settings } from "../api";
import ZoneScreen from "../components/ZoneScreen.vue";
import { formatDollars } from "@/lib/format";
import { formatTokens } from "../format";
import { useLoaded } from "../useLoaded";

const { t } = useI18n();
const { data, state, load } = useLoaded<{ overview: Overview; settings: Settings }>(async () => {
  const [overview, settings] = await Promise.all([getOverview(), getSettings()]);
  if (!overview.ok) return overview;
  if (!settings.ok) return settings;
  return { ok: true, data: { overview: overview.data, settings: settings.data } };
});

const NEAR = 80;
type Notice = { tone: "warning" | "danger" | "info"; text: string; section: string };
const notices = computed<Notice[]>(() => {
  if (!data.value) return [];
  const { overview, settings } = data.value;
  const list: Notice[] = [];
  const percent = overview.cost.percent_used;
  if (percent >= 100) list.push({ tone: "danger", text: t("overview.overLimit"), section: "ai" });
  else if (percent >= NEAR)
    list.push({ tone: "warning", text: t("overview.nearLimit"), section: "ai" });
  if (!settings.claude_model)
    list.push({ tone: "warning", text: t("overview.noModel"), section: "ai" });
  if (overview.opus_to_review)
    list.push({
      tone: "info",
      text: t("overview.opus", { model: overview.opus_to_review }),
      section: "ai",
    });
  if (!settings.support_email)
    list.push({ tone: "warning", text: t("overview.noSupport"), section: "support" });
  return list;
});
</script>

<template>
  <ZoneScreen :title="t('overview.title')" :ready="!!data" :state="state" @retry="load">
    <template v-if="data">
      <section class="flex flex-col gap-3">
        <h2 class="font-display text-xl text-text">{{ t("overview.notices") }}</h2>
        <p v-if="!notices.length" class="text-muted">{{ t("overview.noNotices") }}</p>
        <BaseAlert v-for="n in notices" :key="n.text" quiet :tone="n.tone" :title="n.text">
          <RouterLink :to="{ name: n.section }" class="inline-flex min-h-11 items-center">
            {{ t("overview.go", { section: t(`app.nav.${n.section}`) }) }}
          </RouterLink>
        </BaseAlert>
      </section>
      <section class="flex flex-col gap-2">
        <h2 class="font-display text-xl text-text">{{ t("overview.spend") }}</h2>
        <p class="num text-2xl font-semibold text-text" data-testid="spend">
          {{ formatDollars(data.overview.cost.dollars) }}
        </p>
        <!-- La cifra está debajo: la barra solo la dibuja. -->
        <div class="h-3 overflow-hidden rounded-full bg-surface-alt" aria-hidden="true">
          <div
            class="h-full bg-primary"
            :style="{ width: `${Math.min(data.overview.cost.percent_used, 100)}%` }"
          />
        </div>
        <p class="num text-text">
          {{ t("overview.percent", { percent: data.overview.cost.percent_used }) }} ·
          {{
            t("overview.tokens", {
              used: formatTokens(data.overview.cost.tokens),
              limit: formatTokens(data.settings.ai_global_token_limit),
            })
          }}
        </p>
        <p v-if="data.overview.cost.models_without_price.length" class="text-sm text-warning">
          {{
            t("overview.unpriced", {
              models: data.overview.cost.models_without_price.join(", "),
            })
          }}
        </p>
      </section>
      <dl class="grid gap-4 sm:grid-cols-3">
        <div>
          <dt class="text-sm text-muted">
            {{ t("overview.standard") }}
          </dt>
          <dd class="num text-xl font-semibold">{{ data.overview.standard_accounts }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">
            {{ t("overview.courtesy") }}
          </dt>
          <dd class="num text-xl font-semibold">{{ data.overview.courtesy_accounts }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">{{ t("overview.registration") }}</dt>
          <dd class="text-xl font-semibold">
            {{ t(data.overview.registration_open ? "value.open" : "value.closed") }}
          </dd>
        </div>
      </dl>
    </template>
  </ZoneScreen>
</template>
