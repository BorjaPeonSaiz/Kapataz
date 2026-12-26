<script setup lang="ts">
// Campo oculto de las fotos (docs/10 §3.1): en el móvil abre la cámara trasera y en el escritorio,
// el selector. `open()` tiene que llamarse desde la pulsación de un botón.
import { ref } from "vue";
import { PHOTO_ACCEPT } from "./photos";

const emit = defineEmits<{ photos: [files: File[]] }>();
const input = ref<HTMLInputElement | null>(null);
defineExpose({ open: () => input.value?.click() });

function onPick() {
  const files = Array.from(input.value?.files ?? []);
  // Vacío, para que la misma foto se pueda volver a elegir.
  if (input.value) input.value.value = "";
  if (files.length) emit("photos", files);
}
</script>

<template>
  <input
    ref="input"
    type="file"
    :accept="PHOTO_ACCEPT"
    capture="environment"
    multiple
    class="sr-only"
    tabindex="-1"
    aria-hidden="true"
    data-testid="photo-input"
    @change="onPick"
  />
</template>
