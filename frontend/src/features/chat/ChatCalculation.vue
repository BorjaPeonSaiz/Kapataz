<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import type { ChatStep } from "./sse";
import { describeSteps, type Translate } from "./steps";

// «Cómo lo he calculado» (RF-CO-07): qué consultó el asistente en este turno. Los valores de
// texto libre se pintan como texto (la interpolación de Vue los escapa), nunca como HTML.
const props = defineProps<{ steps: ChatStep[] }>();

const { t } = useI18n();
const open = ref(false);
const views = computed(() => describeSteps(props.steps, t as Translate));
</script>

<template>
  <BaseDisclosure v-if="views.length > 0" v-model="open" :label="t('chat.calc.button')">
    <div class="rounded-md border border-border bg-surface-alt p-3 text-sm">
      <p class="mb-3 text-muted">{{ t("chat.calc.intro") }}</p>
      <ol class="m-0 flex list-none flex-col gap-3 p-0">
        <li v-for="step in views" :key="step.key" data-testid="calc-step">
          <p class="font-semibold text-text">{{ step.name }}</p>
          <dl
            v-if="step.rows.length"
            class="m-0 mt-1 grid grid-cols-1 gap-y-1 sm:grid-cols-[max-content_1fr] sm:gap-x-4"
          >
            <template v-for="row in step.rows" :key="row.label">
              <dt class="text-muted">{{ row.label }}</dt>
              <dd class="m-0 mb-1 break-words text-text sm:mb-0">{{ row.value }}</dd>
            </template>
          </dl>
          <p class="mt-1 text-text">{{ step.result }}</p>
        </li>
      </ol>
    </div>
  </BaseDisclosure>
</template>
