<script setup lang="ts">
// El registro de cambios de la plataforma (RF-SA-06). Solo lectura.
import { onMounted } from "vue";
import { useI18n } from "vue-i18n";
import { getChanges, type Change } from "../api";
import PageFooter from "../components/PageFooter.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { formatInstant } from "@/lib/format";
import { formatTokens } from "../format";
import { useSettingText } from "../settingText";
import { usePages } from "../usePages";

const { t, te } = useI18n();
const text = useSettingText();
const pages = usePages<Change>(getChanges);
const { items, next, state, loadingMore, moreFailed } = pages;
onMounted(pages.load);

function what(c: Change): string {
  if (c.action === "setting_changed" && c.setting) {
    const key = `setting.${c.setting}`;
    return te(key) ? t(key) : c.setting;
  }
  const key = `changes.action.${c.action}`;
  return te(key) ? t(key) : c.action;
}
function value(c: Change, v: string | null): string {
  if (c.action === "account_limit_changed")
    return v === null ? t("changes.platformLimit") : t("value.tokens", { value: formatTokens(v) });
  return c.setting ? text(c.setting, v) : (v ?? t("changes.none"));
}
</script>

<template>
  <ZoneScreen :title="t('changes.title')" :ready="!!items" :state="state" @retry="pages.load">
    <template v-if="items">
      <p v-if="!items.length" class="text-muted">{{ t("changes.empty") }}</p>
      <div
        v-else
        class="focus-ring relative overflow-x-auto"
        role="region"
        :aria-label="t('changes.table')"
        tabindex="0"
      >
        <table class="w-full border-collapse text-left text-sm text-text">
          <thead>
            <tr class="border-b-2 border-border-strong">
              <th scope="col" class="py-2 pr-3">{{ t("changes.when") }}</th>
              <th scope="col" class="py-2 pr-3">{{ t("changes.what") }}</th>
              <th scope="col" class="py-2 pr-3">{{ t("sheet.before") }}</th>
              <th scope="col" class="py-2 pr-3">{{ t("sheet.after") }}</th>
              <th scope="col" class="py-2">{{ t("changes.who") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in items" :key="c.id" class="border-b border-border align-top">
              <td class="num min-w-32 py-2 pr-3">{{ formatInstant(c.occurred_at) }}</td>
              <th scope="row" class="min-w-40 py-2 pr-3 font-medium">
                {{ what(c) }}
                <span v-if="c.subject_id" class="block break-all text-xs font-normal text-muted">
                  {{ c.subject_id }}
                </span>
              </th>
              <td class="num min-w-28 break-words py-2 pr-3">{{ value(c, c.old_value) }}</td>
              <td class="num min-w-28 break-words py-2 pr-3">{{ value(c, c.new_value) }}</td>
              <td class="min-w-28 break-all py-2">{{ c.admin_email ?? t("changes.server") }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <PageFooter :more="!!next" :loading="loadingMore" :failed="moreFailed" @more="pages.more" />
    </template>
  </ZoneScreen>
</template>
