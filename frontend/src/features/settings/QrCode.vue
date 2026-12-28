<script setup lang="ts">
// Dibuja la matriz que da la API: nunca se inserta HTML del servidor (docs/11 §5.4).
import { computed } from "vue";

const props = defineProps<{ rows: string[]; label: string }>();

// Lo que pide la norma alrededor, en cuadros.
const MARGIN = 4;
const size = computed(() => props.rows.length + 2 * MARGIN);
const path = computed(() =>
  props.rows
    .flatMap((row, y) =>
      [...row.matchAll(/1+/g)].map(
        (run) => `M${run.index + MARGIN} ${y + MARGIN}h${run[0].length}v1h-${run[0].length}z`,
      ),
    )
    .join(""),
);
</script>

<template>
  <!-- Siempre negro sobre blanco, también en el tema oscuro: muchos lectores no lo leen al revés. -->
  <svg
    role="img"
    :aria-label="label"
    :viewBox="`0 0 ${size} ${size}`"
    class="h-56 w-56 max-w-full rounded-md"
    shape-rendering="crispEdges"
  >
    <rect width="100%" height="100%" fill="white" />
    <path :d="path" fill="black" />
  </svg>
</template>
