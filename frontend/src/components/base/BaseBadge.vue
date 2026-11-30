<script setup lang="ts">
import { computed } from "vue";

type Tone = "neutral" | "progress" | "success" | "warning" | "danger" | "draft";

const props = withDefaults(defineProps<{ tone?: Tone }>(), { tone: "neutral" });

// Siempre icono + texto: el estado nunca depende solo del color (RNF-10).
const toneClasses: Record<Tone, string> = {
  neutral: "bg-surface-alt text-text border-border-strong",
  progress: "bg-info-bg text-primary border-primary",
  success: "bg-success-bg text-success border-success",
  warning: "bg-warning-bg text-warning border-warning",
  danger: "bg-danger-bg text-danger border-danger",
  draft: "bg-draft-bg text-draft border-draft border-dashed",
};

const icons: Record<Exclude<Tone, "progress">, string> = {
  neutral:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v1a1 1 0 1 1-2 0V7Zm0 4a1 1 0 1 1 2 0v3a1 1 0 1 1-2 0v-3Z",
  success:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm3.7-9.3a1 1 0 0 0-1.4-1.4L9 10.6 7.7 9.3a1 1 0 0 0-1.4 1.4l2 2a1 1 0 0 0 1.4 0l4-4Z",
  warning:
    "M8.3 3.2a2 2 0 0 1 3.4 0l5.5 9.6A2 2 0 0 1 15.5 16h-11a2 2 0 0 1-1.7-3.2l5.5-9.6ZM10 7a1 1 0 0 0-1 1v3a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1Zm0 7.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z",
  danger:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v4a1 1 0 1 1-2 0V7Zm1 8a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z",
  draft: "M13.6 3.4a2 2 0 0 1 2.8 2.8l-8.5 8.5-3.4.6.6-3.4 8.5-8.5Z",
};

const iconPath = computed(() => (props.tone === "progress" ? null : icons[props.tone]));
</script>

<template>
  <span
    class="inline-flex min-h-7 items-center gap-1 rounded-full border px-3 py-0.5 font-sans text-xs"
    :class="toneClasses[tone]"
  >
    <svg
      v-if="tone === 'progress'"
      class="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      data-testid="badge-spinner"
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
      v-else
      class="h-4 w-4 shrink-0"
      viewBox="0 0 20 20"
      fill="currentColor"
      aria-hidden="true"
      data-testid="badge-icon"
    >
      <path :d="iconPath ?? ''" />
    </svg>
    <span><slot /></span>
  </span>
</template>
