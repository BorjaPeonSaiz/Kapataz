<script setup lang="ts">
import { computed } from "vue";

type Tone = "neutral" | "progress" | "success" | "warning" | "danger" | "draft";

type Icon =
  | "pencil"
  | "send"
  | "check"
  | "x"
  | "clock"
  | "half"
  | "double-check"
  | "layers"
  | "lock"
  | "circle"
  | "return"
  | "minus"
  | "cart";

const props = withDefaults(
  defineProps<{
    tone?: Tone;
    /** Sustituye al icono del tono (estados de presupuesto): siempre va con texto. */
    icon?: Icon;
  }>(),
  { tone: "neutral" },
);

const customIcons: Record<Icon, string> = {
  pencil: "M13.6 3.4a2 2 0 0 1 2.8 2.8l-8.5 8.5-3.4.6.6-3.4 8.5-8.5Z",
  send: "M2.9 2.3a1 1 0 0 1 1.1-.1l13 7a1 1 0 0 1 0 1.8l-13 7a1 1 0 0 1-1.4-1.1l1.4-5.1 6.4-.8-6.4-.8L2.6 3.3a1 1 0 0 1 .3-1Z",
  check:
    "M16.7 5.3a1 1 0 0 1 0 1.4l-8 8a1 1 0 0 1-1.4 0l-4-4a1 1 0 1 1 1.4-1.4L8 12.6l7.3-7.3a1 1 0 0 1 1.4 0Z",
  x: "M5.3 5.3a1 1 0 0 1 1.4 0L10 8.6l3.3-3.3a1 1 0 1 1 1.4 1.4L11.4 10l3.3 3.3a1 1 0 0 1-1.4 1.4L10 11.4l-3.3 3.3a1 1 0 0 1-1.4-1.4L8.6 10 5.3 6.7a1 1 0 0 1 0-1.4Z",
  clock:
    "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm1-12a1 1 0 1 0-2 0v4a1 1 0 0 0 .3.7l2.5 2.5a1 1 0 0 0 1.4-1.4L11 9.6V6Z",
  half: "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm0-2V4a6 6 0 0 1 0 12Z",
  "double-check":
    "M12.7 5.3a1 1 0 0 1 0 1.4l-6 6a1 1 0 0 1-1.4 0l-3-3a1 1 0 1 1 1.4-1.4L6 10.6l5.3-5.3a1 1 0 0 1 1.4 0Zm5 0a1 1 0 0 1 0 1.4l-6 6a1 1 0 0 1-1.4-1.4l6-6a1 1 0 0 1 1.4 0Z",
  layers:
    "M10 2 2 6l8 4 8-4-8-4ZM3.4 9.1 2 9.8l8 4 8-4-1.4-.7L10 12.4 3.4 9.1Zm0 3.8-1.4.7 8 4 8-4-1.4-.7L10 16.2l-6.6-3.3Z",
  lock: "M10 2a4 4 0 0 0-4 4v2H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-1V6a4 4 0 0 0-4-4Zm2 6V6a2 2 0 1 0-4 0v2h4Z",
  circle: "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm0-2a6 6 0 1 1 0-12 6 6 0 0 1 0 12Z",
  return:
    "M8.7 3.3a1 1 0 0 1 0 1.4L6.4 7H12a5 5 0 0 1 0 10H9a1 1 0 1 1 0-2h3a3 3 0 0 0 0-6H6.4l2.3 2.3a1 1 0 0 1-1.4 1.4l-4-4a1 1 0 0 1 0-1.4l4-4a1 1 0 0 1 1.4 0Z",
  cart: "M2 3a1 1 0 0 1 1-1h1.6a1 1 0 0 1 1 .8L5.8 4H17a1 1 0 0 1 1 1.2l-1.4 6.5a1 1 0 0 1-1 .8H7.5l.2 1H15a1 1 0 1 1 0 2H6.9a1 1 0 0 1-1-.8L3.8 4H3a1 1 0 0 1-1-1Zm5 15.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Zm8 0a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Z",
  minus: "M4 10a1 1 0 0 1 1-1h10a1 1 0 1 1 0 2H5a1 1 0 0 1-1-1Z",
};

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

const iconPath = computed(() => {
  if (props.icon) return customIcons[props.icon];
  return props.tone === "progress" ? null : icons[props.tone];
});
</script>

<template>
  <span
    class="inline-flex min-h-7 items-center gap-1 rounded-full border px-3 py-0.5 font-sans text-xs"
    :class="toneClasses[tone]"
  >
    <svg
      v-if="tone === 'progress' && !icon"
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
      fill-rule="evenodd"
      aria-hidden="true"
      data-testid="badge-icon"
    >
      <path :d="iconPath ?? ''" />
    </svg>
    <span><slot /></span>
  </span>
</template>
