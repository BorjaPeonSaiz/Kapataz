<script setup lang="ts">
// Banda de la demostración (docs/08 §6.1, CA-FA-06): en todas las pantallas con sesión, en el
// orden de lectura tras el enlace de salto. No es fija sobre el contenido, para no tapar el foco
// (WCAG 2.4.11); su alto se publica en `--demo-band-h` para las pantallas de alto completo.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import SupportText from "@/components/base/SupportText.vue";
import { usePublishedHeight } from "@/lib/usePublishedHeight";
import { useSpace } from "./useSpace";

const { t } = useI18n();
const space = useSpace();
const root = ref<HTMLElement | null>(null);
const emptying = ref(false);
usePublishedHeight(root, "--demo-band-h");

function askToEmpty() {
  space.problem.value = null;
  emptying.value = true;
}
</script>

<template>
  <div ref="root" class="px-4 pt-2 sm:px-6" data-testid="demo-band">
    <BaseAlert tone="warning" quiet :title="t('demo.band')">
      <p v-if="space.problem.value && !emptying" role="alert" class="font-semibold">
        <SupportText :text="t(space.problem.value)" />
      </p>
      <template #actions>
        <BaseButton
          write
          variant="secondary"
          :loading="space.switching.value"
          @click="space.leave()"
        >
          {{ t("demo.leave") }}
        </BaseButton>
        <BaseButton variant="ghost" :disabled="space.switching.value" @click="askToEmpty">
          <!-- En el móvil, el texto corto: con el largo, los botones van en dos filas. -->
          <span aria-hidden="true" class="sm:hidden">{{ t("demo.empty.confirm") }}</span>
          <span class="sr-only sm:not-sr-only">{{ t("demo.empty.action") }}</span>
        </BaseButton>
      </template>
    </BaseAlert>
    <ConfirmSheet
      v-if="emptying"
      write
      danger
      :title="t('demo.empty.title')"
      :body="t('demo.empty.body')"
      :confirm-label="t('demo.empty.confirm')"
      :cancel-label="t('demo.cancel')"
      :loading="space.switching.value"
      @confirm="space.empty()"
      @cancel="emptying = false"
    >
      <p>{{ t("demo.empty.work") }}</p>
      <BaseAlert
        v-if="space.problem.value"
        tone="danger"
        class="mt-3"
        :title="t(space.problem.value)"
      />
    </ConfirmSheet>
  </div>
</template>
