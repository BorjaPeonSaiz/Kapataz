<script setup lang="ts">
// Campo oculto de las fotos (docs/10 §3.1): en el móvil abre la cámara trasera y en el escritorio,
// el selector. `open()` tiene que llamarse desde la pulsación de un botón.
import { ref } from "vue";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { PHOTO_ACCEPT } from "./photos";

const emit = defineEmits<{ photos: [files: File[]] }>();
const input = ref<HTMLInputElement | null>(null);
// Con el dedo se hace una foto cada vez; pedir varias puede abrir la galería en vez de la cámara.
const touch = useMediaQuery("(pointer: coarse)");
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
    :multiple="!touch"
    class="sr-only"
    tabindex="-1"
    aria-hidden="true"
    data-testid="photo-input"
    @change="onPick"
  />
</template>
