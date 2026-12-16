<script setup lang="ts">
// Enlace con el aspecto de BaseButton (navegación que parece acción: «Nuevo presupuesto»,
// «Abrir el presupuesto»). Es un <a>: se abre en pestaña nueva y no hace falta JavaScript.
import { RouterLink, type RouteLocationRaw } from "vue-router";

withDefaults(
  defineProps<{
    to: RouteLocationRaw;
    variant?: "primary" | "secondary" | "ghost";
    size?: "md" | "lg";
    block?: boolean;
  }>(),
  { variant: "primary", size: "md", block: false },
);

const variantClasses = {
  primary:
    "bg-primary text-on-primary border-2 border-transparent hover-hover:hover:bg-primary-hover",
  secondary:
    "bg-transparent text-text border-2 border-border-strong hover-hover:hover:bg-surface-alt",
  ghost: "bg-transparent text-primary border-2 border-transparent hover-hover:hover:bg-surface-alt",
} as const;
</script>

<template>
  <RouterLink
    :to="to"
    class="focus-ring inline-flex items-center justify-center gap-2 rounded-full px-6 font-sans text-base font-semibold no-underline"
    :class="[
      variantClasses[variant],
      size === 'lg' ? 'min-h-12' : 'min-h-11',
      block ? 'w-full' : '',
    ]"
  >
    <slot />
  </RouterLink>
</template>
