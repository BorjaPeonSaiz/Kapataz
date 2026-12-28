<script setup lang="ts">
// Activar el segundo factor (docs/11 §5.4). En el móvil no se puede escanear la propia pantalla:
// allí van primero el enlace y la clave.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { copyText } from "@/lib/clipboard";
import { useMediaQuery } from "@/lib/useMediaQuery";
import PasswordAndCodeForm from "./PasswordAndCodeForm.vue";
import QrCode from "./QrCode.vue";
import { activateSecondFactor, type SecondFactorSetup } from "./securityApi";

const props = defineProps<{ setup: SecondFactorSetup }>();
defineEmits<{ activated: [codes: string[]]; cancel: []; stale: [] }>();

const { t } = useI18n();
const touch = useMediaQuery("(pointer: coarse)");
// De cuatro en cuatro, para copiarla a mano sin perderse.
const secret = computed(() => props.setup.secret.replace(/.{4}(?=.)/g, "$& "));
const copied = ref("");
async function copy() {
  const done = await copyText(props.setup.secret);
  copied.value = t(done ? "settings.security.copied" : "settings.security.copyFailed");
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <p class="text-text">{{ t("settings.security.factor.step1") }}</p>
    <a
      v-if="touch"
      :href="setup.app_uri"
      class="focus-ring inline-flex min-h-11 items-center self-start font-semibold"
    >
      {{ t("settings.security.factor.openApp") }}
    </a>
    <template v-else>
      <p class="text-text">{{ t("settings.security.factor.scan") }}</p>
      <QrCode :rows="setup.qr" :label="t('settings.security.factor.qr')" />
    </template>
    <div class="flex flex-col gap-1">
      <p class="text-sm text-muted">{{ t("settings.security.factor.key") }}</p>
      <div class="flex flex-wrap items-center gap-3">
        <code class="break-words text-text" data-testid="second-factor-key">{{ secret }}</code>
        <BaseButton variant="secondary" @click="copy">{{ t("settings.security.copy") }}</BaseButton>
      </div>
      <p role="status" class="text-sm text-muted">{{ copied }}</p>
    </div>
    <BaseDisclosure v-if="touch" :label="t('settings.security.factor.showQr')">
      <QrCode :rows="setup.qr" :label="t('settings.security.factor.qr')" />
    </BaseDisclosure>
    <p class="text-text">{{ t("settings.security.factor.step2") }}</p>
    <PasswordAndCodeForm
      :run="activateSecondFactor"
      :submit="t('settings.security.factor.activate')"
      @done="$emit('activated', $event.recovery_codes)"
      @cancel="$emit('cancel')"
      @stale="$emit('stale')"
    />
  </div>
</template>
