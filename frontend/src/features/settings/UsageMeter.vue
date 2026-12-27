<script setup lang="ts">
// Consumo de IA del mes (docs/11 §4, D5): barra con el porcentaje en texto, cuándo se renueva y el
// detalle en tokens. La cifra es la misma que usa el límite (ADR-028).
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDayMonthLong, formatQuantity, writtenDay } from "@/lib/format";
import { useSessionStore } from "@/stores/session";
import { getUsage, type Usage } from "./api";

const { t } = useI18n();
const session = useSessionStore();

const usage = ref<Usage | null>(null);
const failed = ref(false);

// El último turno puede pasarse un poco del límite: la barra no pasa de 100.
const percent = computed(() => Math.min(100, usage.value?.percent_used ?? 0));
const renewal = computed(() => formatDayMonthLong(writtenDay(usage.value?.period_end)));
const spent = computed(() => usage.value?.limit_reached === true);

async function load() {
  failed.value = false;
  const r = await getUsage();
  if (r.ok) usage.value = r.data;
  else if (r.status === 401) session.clear();
  else failed.value = true;
}
onMounted(load);
</script>

<template>
  <BaseAlert v-if="failed" tone="danger" :title="t('settings.usage.error')">
    <template #actions>
      <BaseButton variant="secondary" @click="load">{{ t("settings.usage.retry") }}</BaseButton>
    </template>
  </BaseAlert>
  <div v-else-if="!usage" aria-busy="true">
    <div class="h-16 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none" />
    <p class="sr-only" role="status">{{ t("settings.usage.loading") }}</p>
  </div>
  <div v-else class="flex flex-col gap-2">
    <div class="flex items-center gap-3">
      <div
        role="progressbar"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="percent"
        :aria-valuetext="t('settings.usage.percent', { percent })"
        :aria-label="t('settings.usage.title')"
        class="h-3 min-w-0 flex-1 overflow-hidden rounded-full border border-border-strong bg-surface-alt"
      >
        <div
          class="h-full"
          :class="usage.near_limit || spent ? 'bg-warning' : 'bg-primary'"
          :style="{ width: `${percent}%` }"
        />
      </div>
      <span class="num font-semibold text-text" aria-hidden="true">{{
        t("settings.usage.percent", { percent })
      }}</span>
    </div>
    <BaseAlert v-if="spent" tone="warning" :title="t('settings.usage.spent')">
      {{ t("settings.usage.spentBody", { date: renewal }) }}
    </BaseAlert>
    <template v-else>
      <BaseAlert v-if="usage.near_limit" tone="warning" :title="t('settings.usage.near')" />
      <p class="text-text">{{ t("settings.usage.renews", { date: renewal }) }}</p>
    </template>
    <p class="num text-sm text-muted">
      {{
        t("settings.usage.tokens", {
          used: formatQuantity(String(usage.used_tokens)),
          limit: formatQuantity(String(usage.limit_tokens)),
        })
      }}
    </p>
    <p v-if="session.user?.space === 'demo'" class="text-sm text-muted">
      {{ t("settings.usage.shared") }}
    </p>
  </div>
</template>
