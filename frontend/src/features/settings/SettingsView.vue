<script setup lang="ts">
// Ajustes (docs/11 §4): consumo de IA, apariencia, seguridad, cómo se usa la IA y versión. Lo que
// aún no existe (tus datos, suscripción) no se enseña.
import { computed, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import AiNoticeText from "@/features/aiNotice/AiNoticeText.vue";
import InstallSection from "@/features/pwa/InstallSection.vue";
import { formatDateLong } from "@/lib/format";
import { currentTheme, setTheme, type Theme } from "@/lib/theme";
import { useSessionStore } from "@/stores/session";
import { getVersion } from "./api";
import UsageMeter from "./UsageMeter.vue";

const { t } = useI18n();
const session = useSessionStore();

const THEMES: Theme[] = ["system", "light", "dark"];
const theme = ref(currentTheme());
function choose(next: Theme) {
  theme.value = next;
  setTheme(next);
}

const accepted = computed(() => {
  const notice = session.user?.ai_notice;
  return notice && !notice.pending
    ? t("settings.ai.accepted", { date: formatDateLong(notice.accepted_at) })
    : t("settings.ai.pending");
});

const version = ref<string | null>(null);
onMounted(async () => {
  version.value = await getVersion();
});
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-xl flex-col gap-8 p-4 pb-10">
    <h1 class="font-display text-2xl text-text">{{ t("settings.title") }}</h1>

    <section class="flex flex-col gap-3" aria-labelledby="settings-usage">
      <h2 id="settings-usage" class="font-display text-xl text-text">
        {{ t("settings.usage.title") }}
      </h2>
      <UsageMeter />
    </section>

    <fieldset>
      <legend class="mb-2 font-display text-xl text-text">{{ t("settings.theme.title") }}</legend>
      <label
        v-for="option in THEMES"
        :key="option"
        class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
      >
        <input
          type="radio"
          name="theme"
          class="focus-ring h-5 w-5 accent-primary"
          :value="option"
          :checked="theme === option"
          @change="choose(option)"
        />
        {{ t(`settings.theme.${option}`) }}
      </label>
      <p class="mt-1 text-sm text-muted">{{ t("settings.theme.hint") }}</p>
    </fieldset>

    <InstallSection />

    <RouterLink
      :to="{ name: 'security' }"
      class="focus-ring flex min-h-11 items-center justify-between gap-3 rounded-md border border-border bg-surface p-4 text-text no-underline hover-hover:hover:bg-surface-alt"
    >
      <span class="flex flex-col">
        <span class="font-semibold">{{ t("settings.security.title") }}</span>
        <span class="text-sm text-muted">{{ t("settings.security.hint") }}</span>
      </span>
      <span aria-hidden="true" class="text-xl text-muted">›</span>
    </RouterLink>

    <section class="flex flex-col gap-3" aria-labelledby="settings-ai">
      <h2 id="settings-ai" class="font-display text-xl text-text">{{ t("settings.ai.title") }}</h2>
      <BaseDisclosure :label="t('settings.ai.read')">
        <div class="flex flex-col gap-3 rounded-md border border-border bg-surface p-4">
          <AiNoticeText />
          <p class="text-sm text-muted">{{ accepted }}</p>
        </div>
      </BaseDisclosure>
    </section>

    <p v-if="version" class="border-t border-border pt-4 text-sm text-muted">
      {{ t("settings.version", { version }) }}
    </p>
  </main>
</template>
