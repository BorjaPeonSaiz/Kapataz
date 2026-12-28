<script setup lang="ts">
// Los 10 códigos de recuperación. Solo se enseñan aquí y una vez (docs/11 §5.4).
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteLeave } from "vue-router";
import BaseButton from "@/components/base/BaseButton.vue";
import FormError from "@/features/account/FormError.vue";
import { download } from "@/features/quotes/usePdfDelivery";
import { copyText } from "@/lib/clipboard";
import { useSessionStore } from "@/stores/session";

const props = defineProps<{ codes: string[] }>();
defineEmits<{ saved: [] }>();

const { t } = useI18n();
const title = ref<HTMLElement>();
const saved = ref(false);
const copied = ref("");
const warned = ref(false);
const box = ref<HTMLInputElement>();
const session = useSessionStore();

// Irse sin guardarlos los pierde, y los que hubiera antes ya no valen. Sin sesión no se retiene.
onBeforeRouteLeave(() => {
  if (saved.value || !session.user) return true;
  warned.value = true;
  box.value?.focus();
  return false;
});
function onBeforeUnload(event: BeforeUnloadEvent) {
  if (!saved.value) event.preventDefault();
}
onMounted(() => {
  window.addEventListener("beforeunload", onBeforeUnload);
  // El botón que se pulsó ya no está: el foco va al resultado.
  title.value?.focus();
});
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

const asText = () => [t("settings.security.codes.fileTitle"), "", ...props.codes, ""].join("\r\n");
async function copy() {
  const done = await copyText(props.codes.join("\n"));
  copied.value = t(done ? "settings.security.copied" : "settings.security.copyFailed");
}
const save = () =>
  download(
    new Blob([asText()], { type: "text/plain;charset=utf-8" }),
    t("settings.security.codes.fileName"),
  );
</script>

<template>
  <div class="flex flex-col gap-4">
    <h3 ref="title" tabindex="-1" class="font-semibold text-text outline-none">
      {{ t("settings.security.codes.title") }}
    </h3>
    <p class="text-text">{{ t("settings.security.codes.body") }}</p>
    <ul
      class="grid grid-cols-1 gap-x-6 gap-y-2 rounded-md border border-border bg-surface p-4 text-text min-[360px]:grid-cols-2"
    >
      <li v-for="code in codes" :key="code">
        <code>{{ code }}</code>
      </li>
    </ul>
    <div class="flex flex-wrap gap-2">
      <BaseButton variant="secondary" @click="copy">{{ t("settings.security.copy") }}</BaseButton>
      <BaseButton variant="secondary" @click="save">
        {{ t("settings.security.codes.download") }}
      </BaseButton>
    </div>
    <p role="status" class="text-sm text-muted">{{ copied }}</p>
    <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
      <input ref="box" v-model="saved" type="checkbox" class="focus-ring h-5 w-5 accent-primary" />
      {{ t("settings.security.codes.saved") }}
    </label>
    <FormError :message="warned && !saved ? t('settings.security.codes.notSaved') : ''" />
    <BaseButton size="lg" :disabled="!saved" @click="$emit('saved')">
      {{ t("settings.security.codes.finish") }}
    </BaseButton>
  </div>
</template>
