<script setup lang="ts">
// Hoja de la demostración (docs/08 §6.1, docs/11 §7). Con los datos de ejemplo ya cargados, entra;
// sin ellos, se elige el oficio, se cargan y después entra.
import { computed, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useSpace, type DemoTrade } from "./useSpace";

const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const space = useSpace();
const uid = useId();

const TRADES: readonly DemoTrade[] = ["electricista", "albanil"];
const trade = ref<DemoTrade | null>(null);

const nextStep = () => (space.demoAvailable.value ? "enter" : "load");
const mode = ref<"enter" | "load">(nextStep());
// Entre que se cargan y se entra ya hay datos, pero la hoja sigue diciendo lo que está haciendo.
watch([space.demoAvailable, space.switching], () => {
  if (!space.switching.value) mode.value = nextStep();
});
const preparing = computed(() => mode.value === "load" && space.switching.value);

// Lo que falló antes de abrirla no es de esta hoja.
if (!space.switching.value) space.problem.value = null;

function confirm() {
  if (mode.value === "enter") void space.enter();
  else if (trade.value) void space.load(trade.value);
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t(`demo.${mode}.title`)"
    :body="t(`demo.${mode}.body`)"
    :confirm-label="t(`demo.${mode}.confirm`)"
    :cancel-label="t('demo.cancel')"
    :loading="space.switching.value"
    :confirm-disabled="mode === 'load' && !trade"
    :disabled-reason="t('demo.load.chooseTrade')"
    @confirm="confirm"
    @cancel="emit('close')"
  >
    <fieldset v-if="mode === 'load'" :disabled="space.switching.value" class="flex flex-col">
      <legend class="font-semibold">{{ t("demo.load.trade") }}</legend>
      <label
        v-for="option in TRADES"
        :key="option"
        class="flex min-h-11 cursor-pointer items-center gap-3"
      >
        <input
          v-model="trade"
          type="radio"
          :name="`${uid}-trade`"
          :value="option"
          class="focus-ring h-5 w-5 shrink-0"
        />
        {{ t(`demo.load.trades.${option}`) }}
      </label>
    </fieldset>
    <p role="status" :class="preparing && 'mt-3'">
      {{ preparing ? t("demo.load.preparing") : "" }}
    </p>
    <BaseAlert
      v-if="space.problem.value"
      tone="danger"
      class="mt-3"
      :title="t(space.problem.value)"
    />
  </ConfirmSheet>
</template>
