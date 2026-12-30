<script setup lang="ts">
// Hoja del aviso de IA (docs/11 §4.1). «Ahora no» deja usar todo lo demás.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { aiNoticeStale } from "@/api/aiNotice";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { reloadLatest } from "@/features/pwa/updates";
import { useAiNoticeStore } from "@/stores/aiNotice";
import AiNoticeText from "./AiNoticeText.vue";

const { t } = useI18n();
const notice = useAiNoticeStore();

// El texto nuevo viene en la versión nueva de la app.
const reloading = ref(false);
async function reload() {
  reloading.value = true;
  await reloadLatest();
  // Con un editor a medias, el navegador pregunta y se puede decir que no.
  reloading.value = false;
}
</script>

<template>
  <ConfirmSheet
    v-if="aiNoticeStale"
    key="stale"
    :title="t('aiNotice.stale.title')"
    :body="t('aiNotice.stale.body')"
    :confirm-label="t('aiNotice.stale.reload')"
    :cancel-label="t('aiNotice.decline')"
    :loading="reloading"
    data-testid="ai-notice-stale"
    @confirm="reload"
    @cancel="aiNoticeStale = false"
  />
  <ConfirmSheet
    v-else-if="notice.asking"
    key="ask"
    write
    :title="t('aiNotice.title')"
    :confirm-label="t('aiNotice.accept')"
    :cancel-label="t('aiNotice.decline')"
    :loading="notice.saving"
    read-first
    data-testid="ai-notice-sheet"
    @confirm="notice.accept()"
    @cancel="notice.decline()"
  >
    <AiNoticeText />
    <p v-if="notice.failed" role="alert" class="mt-3 text-danger">{{ t("aiNotice.failed") }}</p>
  </ConfirmSheet>
</template>
