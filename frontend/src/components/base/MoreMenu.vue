<script setup lang="ts">
// Menú «Más» (docs/07 §5.2): botón de 44 px que abre una lista de acciones. Flechas, Inicio,
// Fin y Escape; Escape devuelve el foco al botón. Se cierra al salir el foco del menú.
import { nextTick, ref, useId } from "vue";

export type MenuItem = { key: string; label: string };

defineProps<{
  label: string;
  buttonLabel: string;
  items: MenuItem[];
  /** La página actual es una de las del menú (navegación): el botón lo dice con aria-current. */
  current?: boolean;
}>();
const emit = defineEmits<{ select: [key: string] }>();

const uid = useId();
const menuId = `menu-${uid}`;
const open = ref(false);
const root = ref<HTMLElement | null>(null);
const button = ref<HTMLButtonElement | null>(null);

const entries = () => [...(root.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];

async function toggle() {
  open.value = !open.value;
  if (open.value) {
    await nextTick();
    entries()[0]?.focus();
  }
}

function close(returnFocus = false) {
  open.value = false;
  if (returnFocus) button.value?.focus();
}

function onKeydown(event: KeyboardEvent) {
  const nodes = entries();
  const i = nodes.indexOf(document.activeElement as HTMLElement);
  const go = (n: number) => {
    event.preventDefault();
    nodes[(n + nodes.length) % nodes.length]?.focus();
  };
  if (event.key === "ArrowDown") go(i + 1);
  else if (event.key === "ArrowUp") go(i - 1);
  else if (event.key === "Home") go(0);
  else if (event.key === "End") go(nodes.length - 1);
  else if (event.key === "Escape") {
    event.stopPropagation();
    close(true);
  } else if (event.key === "Tab") close();
}

function onFocusout(event: FocusEvent) {
  const next = event.relatedTarget as Node | null;
  if (open.value && next && !root.value?.contains(next)) close();
}

function pick(key: string) {
  // El foco vuelve al botón «Más»: es el elemento al que devolverá el foco la hoja que se abra.
  close(true);
  emit("select", key);
}
</script>

<template>
  <div ref="root" class="relative" @focusout="onFocusout">
    <button
      ref="button"
      type="button"
      class="focus-ring inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-full border-2 border-border-strong px-4 font-semibold text-text hover-hover:hover:bg-surface-alt"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      :aria-label="label"
      :aria-current="current ? 'page' : undefined"
      :class="current ? 'border-primary bg-surface-alt' : ''"
      @click="toggle"
    >
      {{ buttonLabel }}
    </button>
    <ul
      v-if="open"
      :id="menuId"
      role="menu"
      :aria-label="label"
      class="absolute right-0 top-full z-30 mt-1 max-h-[75dvh] min-w-56 overflow-y-auto rounded-md border-2 border-border-strong bg-surface py-1 shadow-2"
      @keydown="onKeydown"
    >
      <li v-for="item in items" :key="item.key" role="none">
        <button
          type="button"
          role="menuitem"
          class="focus-ring flex min-h-11 w-full cursor-pointer items-center px-4 text-left text-text hover-hover:hover:bg-surface-alt"
          @click="pick(item.key)"
        >
          {{ item.label }}
        </button>
      </li>
    </ul>
  </div>
</template>
