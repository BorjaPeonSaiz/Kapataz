<script setup lang="ts">
// Con la red caída a mitad de emitir (CA-FA-24): se comprueba la factura antes de decir nada y, si
// tampoco se puede, solo se ofrece comprobarla otra vez.
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import type { IssuePhase } from "./useIssue";

defineProps<{ phase: IssuePhase }>();
const emit = defineEmits<{ check: [] }>();
const { t } = useI18n();
</script>

<template>
  <BaseAlert v-if="phase === 'checking'" tone="info" :title="t('invoices.issue.checking')" />
  <BaseAlert
    v-if="phase === 'unknown'"
    tone="warning"
    :title="t('invoices.issue.checkFailed')"
    data-testid="issue-unknown"
  >
    <template #actions>
      <BaseButton variant="secondary" @click="emit('check')">
        {{ t("invoices.issue.checkAgain") }}
      </BaseButton>
    </template>
  </BaseAlert>
</template>
