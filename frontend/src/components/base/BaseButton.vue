<script setup lang="ts">
import { computed } from "vue";
import { online } from "@/lib/online";

const props = withDefaults(
  defineProps<{
    /** `fiscal` solo para Emitir y Rectificar (docs/02 §Diseño, docs/08 §1): tinta y candado. */
    variant?: "primary" | "secondary" | "ghost" | "danger" | "fiscal";
    type?: "button" | "submit" | "reset";
    /** El botón principal mide 48 px; el resto, 44 px. */
    size?: "md" | "lg";
    loading?: boolean;
    disabled?: boolean;
    block?: boolean;
    /** Escribe en el servidor: sin conexión se apaga, y el aviso de arriba dice por qué (RF-MO-03). */
    write?: boolean;
    /** Declarado para sumarlo al motivo de sin conexión: como atributo suelto lo pisaría. */
    ariaDescribedby?: string;
  }>(),
  {
    variant: "primary",
    type: "button",
    size: "md",
    loading: false,
    disabled: false,
    block: false,
    write: false,
    ariaDescribedby: undefined,
  },
);

const emit = defineEmits<{ click: [event: MouseEvent] }>();

const offline = computed(() => props.write && !online.value);
const describedby = computed(
  () =>
    [props.ariaDescribedby, offline.value && "offline-notice"].filter(Boolean).join(" ") ||
    undefined,
);
const inactive = computed(() => props.disabled || props.loading || offline.value);

const variantClasses = {
  primary:
    "bg-primary text-on-primary border-2 border-transparent hover-hover:hover:bg-primary-hover active:bg-primary-hover",
  secondary:
    "bg-transparent text-text border-2 border-border-strong hover-hover:hover:bg-surface-alt active:bg-surface-alt",
  ghost:
    "bg-transparent text-primary border-2 border-transparent hover-hover:hover:bg-surface-alt active:bg-surface-alt",
  danger:
    "bg-danger text-on-danger border-2 border-transparent hover-hover:hover:opacity-90 active:opacity-90",
  // Borde doble: la forma lo distingue del primario aunque no se vea el color (RNF-10).
  fiscal:
    "bg-issued text-on-issued border-[5px] border-double border-on-issued hover-hover:hover:opacity-90 active:opacity-90",
} as const;

function onClick(event: MouseEvent) {
  // aria-disabled no bloquea el clic por sí solo.
  if (inactive.value) {
    event.preventDefault();
    return;
  }
  emit("click", event);
}
</script>

<template>
  <button
    :type="type"
    :aria-disabled="inactive || undefined"
    :aria-busy="loading || undefined"
    :aria-describedby="describedby"
    class="focus-ring inline-flex items-center justify-center gap-2 rounded-full px-6 font-sans text-base font-semibold transition-colors duration-150 ease-out"
    :class="[
      variantClasses[variant],
      size === 'lg' ? 'min-h-12' : 'min-h-11',
      block ? 'w-full' : '',
      inactive ? 'cursor-not-allowed opacity-60' : 'cursor-pointer',
    ]"
    @click="onClick"
  >
    <svg
      v-if="loading"
      class="h-5 w-5 animate-spin motion-reduce:animate-none"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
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
      v-else-if="variant === 'fiscal'"
      class="h-5 w-5 shrink-0"
      viewBox="0 0 20 20"
      fill="currentColor"
      aria-hidden="true"
      data-testid="fiscal-lock"
    >
      <path
        fill-rule="evenodd"
        d="M10 2a4 4 0 0 0-4 4v2H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-1V6a4 4 0 0 0-4-4Zm2 6V6a2 2 0 1 0-4 0v2h4Z"
      />
    </svg>
    <slot />
  </button>
</template>
