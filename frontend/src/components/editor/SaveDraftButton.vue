<script setup lang="ts">
// «Guardar», en la barra de abajo de los editores (docs/07 §5.7). El guardado automático sigue:
// esto guarda al momento y lo confirma en el propio botón, porque el estado de la cabecera no se
// ve desde abajo. Si no puede, dice encima por qué.
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";

const CONFIRM_MS = 3000;

const props = defineProps<{
  /** Guarda lo pendiente; devuelve si ha quedado todo guardado. */
  save: () => Promise<boolean>;
  /** Hay algo escrito sin guardar: la confirmación deja de valer. */
  unsaved: boolean;
  /** Por qué está parado el guardado; vacío si no lo está. */
  problem: string;
  disabled: boolean;
}>();
const { t } = useI18n();

const saving = ref(false);
const saved = ref(false);
/** Por qué no se pudo; se queda hasta que se guarde, aunque los reintentos cambien el estado. */
const reason = ref("");
// Si se ha seguido escribiendo mientras se guardaba, no todo está guardado.
const confirmed = computed(() => saved.value && !props.unsaved);
let timer: ReturnType<typeof setTimeout> | undefined;

function clear() {
  clearTimeout(timer);
  saved.value = false;
}

/**
 * El campo que se estaba escribiendo pierde el foco aquí y no al pulsar el ratón: al salir de él
 * puede salir su error, que mueve el botón antes de soltar, y el clic se perdería.
 */
async function press(event: MouseEvent) {
  (event.currentTarget as HTMLElement).focus();
  clear();
  reason.value = "";
  saving.value = true;
  const ok = await props.save();
  await nextTick(); // `problem` llega con el siguiente pintado
  saving.value = false;
  if (!ok) {
    reason.value = props.problem;
    return;
  }
  saved.value = true;
  timer = setTimeout(clear, CONFIRM_MS);
}

watch(
  () => props.unsaved,
  (unsaved) => {
    if (unsaved) clear();
    else reason.value = "";
  },
);
watch(
  () => props.problem,
  (problem) => {
    if (problem && reason.value) reason.value = problem;
  },
);
onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <p
    v-if="reason"
    aria-hidden="true"
    class="order-first basis-full text-sm font-semibold text-warning lg:text-right"
    data-testid="save-problem"
  >
    {{ reason }}
  </p>
  <!-- Ancho fijo: al cambiar de texto no se mueven los botones de al lado. -->
  <BaseButton
    write
    variant="secondary"
    class="min-w-36"
    :loading="saving"
    :disabled="disabled"
    data-testid="save-draft"
    @mousedown.prevent
    @click="press"
  >
    {{ confirmed ? t("quotes.editor.save.saved") : t("quotes.editor.save.saveNow") }}
  </BaseButton>
  <!-- El resultado de cada pulsación, también el motivo de arriba, para el lector de pantalla. -->
  <span class="sr-only" role="status" aria-live="polite" data-testid="save-result">
    {{ confirmed ? t("quotes.editor.save.saved") : reason }}
  </span>
</template>
