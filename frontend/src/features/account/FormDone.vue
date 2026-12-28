<script setup lang="ts">
// El resultado, en el sitio del formulario. El botón que se pulsó ya no está: sin mover el foco
// aquí, un lector de pantalla se quedaría al principio de la página y sin saber qué ha pasado.
import { onMounted, ref } from "vue";

defineProps<{ message: string }>();
const text = ref<HTMLElement>();
onMounted(() => text.value?.focus());
</script>

<template>
  <p
    ref="text"
    role="status"
    tabindex="-1"
    class="rounded-md bg-success-bg p-3 text-success outline-none"
  >
    {{ message }}
  </p>
</template>
