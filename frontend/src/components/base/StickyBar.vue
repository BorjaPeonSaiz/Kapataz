<script setup lang="ts">
// Barra de acción anclada abajo en móvil (docs/07 §11.1): el primario queda al alcance del
// pulgar. Con el teclado en pantalla abierto (altura útil < 420 px) deja de ser fija y pasa al
// final del contenido para no tapar el campo enfocado (CA-PR-117). En portátil no se ancla.
//
// `pinned`, para los editores: se ancla en todos los anchos, con «Guardar» siempre a la vista, y
// ocupa su sitio al final de la página, así que no tapa nada mida lo que mida. Va dentro de un
// contenedor con `p-4` y sin relleno por abajo en el móvil.
import { ref } from "vue";
import { usePublishedHeight } from "@/lib/usePublishedHeight";
import { useShortViewport } from "@/lib/useShortViewport";

const props = defineProps<{ label?: string; pinned?: boolean }>();
const short = useShortViewport();
const root = ref<HTMLElement | null>(null);
// Su alto cambia con el ancho y con los avisos: `main.css` lo usa para que no tape el foco.
if (props.pinned) usePublishedHeight(root, "--sticky-bar-h");
</script>

<template>
  <div
    ref="root"
    :aria-label="label"
    :role="label ? 'group' : undefined"
    class="border-t border-border bg-surface px-4 py-3"
    :class="[
      short
        ? 'mt-4'
        : pinned
          ? 'sticky bottom-0 z-30 -mx-4 mt-6 shadow-2 lg:mx-0'
          : 'fixed inset-x-0 bottom-0 z-30 shadow-2 lg:static lg:border-0 lg:p-0 lg:shadow-none',
    ]"
    :data-pinned="(pinned && !short) || undefined"
    data-testid="sticky-bar"
  >
    <div class="mx-auto flex max-w-column items-center justify-between gap-3 lg:max-w-none">
      <slot />
    </div>
  </div>
</template>
