<script setup lang="ts">
import { useI18n } from "vue-i18n";

withDefaults(
  defineProps<{
    role: "user" | "assistant";
    /** Asistente escribiendo: tres puntos con texto accesible. */
    typing?: boolean;
    /** Respuesta que no se ha podido terminar. */
    failed?: boolean;
    /** Lo que está haciendo el asistente («Consultando tus facturas…»). Manda sobre `typing`. */
    activity?: string;
  }>(),
  { typing: false, failed: false, activity: undefined },
);

const { t } = useI18n();
</script>

<template>
  <div class="flex w-full" :class="role === 'user' ? 'justify-end' : 'justify-start'">
    <div
      class="max-w-[85%] whitespace-pre-wrap break-words rounded-md px-4 py-3 text-base text-text"
      :class="[
        role === 'user' ? 'bg-surface-alt' : 'bg-surface shadow-1',
        failed ? 'border-2 border-danger' : role === 'user' ? '' : 'border border-border',
      ]"
      :data-role="role"
    >
      <span v-if="activity" class="flex items-center gap-2 py-1 text-muted">
        <svg
          class="h-5 w-5 shrink-0 animate-spin motion-reduce:hidden"
          viewBox="0 0 24 24"
          fill="none"
          aria-hidden="true"
          data-testid="activity-spinner"
        >
          <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="3" opacity="0.25" />
          <path
            d="M21 12a9 9 0 0 0-9-9"
            stroke="currentColor"
            stroke-width="3"
            stroke-linecap="round"
          />
        </svg>
        <svg
          class="hidden h-5 w-5 shrink-0 motion-reduce:block"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
          data-testid="activity-idle"
        >
          <path d="M6 3h12M6 21h12M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9" />
        </svg>
        <span>{{ activity }}</span>
      </span>
      <span v-else-if="typing" class="flex items-center gap-1 py-1">
        <span class="sr-only">{{ t("chat.typing") }}</span>
        <span
          v-for="n in 3"
          :key="n"
          aria-hidden="true"
          class="h-2 w-2 animate-pulse rounded-full bg-muted motion-reduce:animate-none"
          :style="{ animationDelay: `${(n - 1) * 150}ms` }"
        />
      </span>
      <template v-else>
        <slot />
        <div v-if="$slots.footer" class="mt-3 flex flex-col gap-3 whitespace-normal">
          <slot name="footer" />
        </div>
      </template>
    </div>
  </div>
</template>
