<script setup lang="ts">
// Combobox con lista (WAI-ARIA 1.2, docs/07 §13): flechas, Intro y Escape; el foco no sale del
// campo (la opción activa se señala con aria-activedescendant). El padre filtra y pasa `options`.
import { computed, ref, useId, watch } from "vue";
import SupportText from "@/components/base/SupportText.vue";

export type ComboOption = { id: string; label: string; hint?: string };

const props = defineProps<{
  label: string;
  options: ComboOption[];
  /** Frase para la región `status` con el número de resultados («3 sugerencias»). */
  resultsLabel?: string;
  hint?: string;
  error?: string;
  placeholder?: string;
  maxlength?: number;
  autocomplete?: string;
  disabled?: boolean;
  readonly?: boolean;
  /** Nombre accesible extra de la lista cuando no hay etiqueta visible. */
  listLabel?: string;
}>();
const emit = defineEmits<{ select: [option: ComboOption]; focus: []; blur: [] }>();
const model = defineModel<string>({ default: "" });

const uid = useId();
const inputId = `combo-${uid}`;
const listId = `${inputId}-list`;
const hintId = `${inputId}-hint`;
const errorId = `${inputId}-error`;
const optionId = (i: number) => `${inputId}-opt-${i}`;

const open = ref(false);
const active = ref(-1);
const input = ref<HTMLInputElement | null>(null);

const expanded = computed(() => open.value && props.options.length > 0);
const describedBy = computed(() => {
  const ids = [props.hint ? hintId : "", props.error ? errorId : ""].filter(Boolean);
  return ids.length ? ids.join(" ") : undefined;
});

watch(
  () => props.options,
  () => {
    active.value = -1;
  },
);

function onInput(event: Event) {
  model.value = (event.target as HTMLInputElement).value;
  open.value = true;
}

function choose(index: number) {
  const option = props.options[index];
  if (!option) return;
  open.value = false;
  active.value = -1;
  emit("select", option);
}

function move(delta: 1 | -1) {
  if (!props.options.length) return;
  open.value = true;
  const n = props.options.length;
  active.value = active.value === -1 ? (delta === 1 ? 0 : n - 1) : (active.value + delta + n) % n;
}

function onKeydown(event: KeyboardEvent) {
  switch (event.key) {
    case "ArrowDown":
      event.preventDefault();
      move(1);
      break;
    case "ArrowUp":
      event.preventDefault();
      move(-1);
      break;
    case "Enter":
      // Con una opción activa se elige; sin ella, Intro no hace nada (no envía formularios).
      if (expanded.value && active.value >= 0) {
        event.preventDefault();
        choose(active.value);
      }
      break;
    case "Escape":
      // Cierra la lista sin cerrar la hoja o la pantalla que lo contiene.
      if (expanded.value) {
        event.preventDefault();
        event.stopPropagation();
        open.value = false;
        active.value = -1;
      }
      break;
  }
}

defineExpose({ focus: () => input.value?.focus() });
</script>

<template>
  <div class="relative flex flex-col gap-1">
    <label :for="inputId" class="text-sm font-medium text-text">{{ label }}</label>
    <input
      :id="inputId"
      ref="input"
      type="text"
      role="combobox"
      aria-autocomplete="list"
      :aria-expanded="expanded"
      :aria-controls="listId"
      :aria-activedescendant="expanded && active >= 0 ? optionId(active) : undefined"
      :aria-invalid="error ? 'true' : undefined"
      :aria-describedby="describedBy"
      :value="model"
      :placeholder="placeholder"
      :maxlength="maxlength"
      :autocomplete="autocomplete ?? 'off'"
      :disabled="disabled"
      :readonly="readonly"
      class="focus-ring min-h-11 w-full rounded-md border-2 bg-surface px-4 font-sans text-base text-text placeholder:text-muted disabled:cursor-not-allowed disabled:opacity-60 read-only:bg-surface-alt"
      :class="error ? 'border-danger' : 'border-border-strong'"
      @input="onInput"
      @keydown="onKeydown"
      @focus="emit('focus')"
      @blur="
        open = false;
        emit('blur');
      "
    />
    <ul
      v-show="expanded"
      :id="listId"
      role="listbox"
      :aria-label="listLabel ?? label"
      class="absolute left-0 right-0 top-full z-20 mt-1 max-h-64 overflow-y-auto rounded-md border-2 border-border-strong bg-surface shadow-2"
    >
      <li
        v-for="(option, i) in options"
        :id="optionId(i)"
        :key="option.id"
        role="option"
        :aria-selected="i === active"
        class="flex min-h-11 cursor-pointer flex-col justify-center px-4 py-2 text-text"
        :class="i === active ? 'bg-surface-alt' : ''"
        @mousedown.prevent
        @click="choose(i)"
      >
        <span class="break-words">{{ option.label }}</span>
        <span v-if="option.hint" class="text-sm text-muted">{{ option.hint }}</span>
      </li>
    </ul>
    <p v-if="hint" :id="hintId" class="text-sm text-muted">{{ hint }}</p>
    <p v-if="error" :id="errorId" class="flex items-start gap-1 text-sm text-danger">
      <svg
        class="mt-0.5 h-4 w-4 shrink-0"
        viewBox="0 0 20 20"
        fill="currentColor"
        aria-hidden="true"
      >
        <path
          fill-rule="evenodd"
          d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v4a1 1 0 1 1-2 0V7Zm1 8a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
          clip-rule="evenodd"
        />
      </svg>
      <span><SupportText :text="error" /></span>
    </p>
    <!-- Una región educada con el número de resultados; solo con la lista abierta. -->
    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">
      {{ expanded ? resultsLabel : "" }}
    </p>
  </div>
</template>
