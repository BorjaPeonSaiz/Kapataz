<script setup lang="ts">
// /presupuestos/:id (docs/07 §3.1): el editor si la versión actual es un borrador y la ficha de
// solo lectura en el resto de estados. En solo lectura (RN-12) el editor no se abre.
import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { useQuotesStore } from "@/stores/quotes";
import QuoteDetail from "./QuoteDetail.vue";
import QuoteEditor from "./QuoteEditor.vue";
import QuoteStateAlerts from "./QuoteStateAlerts.vue";
import { useLoadQuote } from "./useLoadQuote";
import type { LostItem } from "./useQuoteDraft";

const route = useRoute();
const quotes = useQuotesStore();
const { quote, state, load } = useLoadQuote();

const id = computed(() => String(route.params.id));
// Lo escrito que un editor no pudo guardar y pasa al siguiente («Lo que habías escrito»).
const carried = ref<LostItem[]>([]);
watch(
  id,
  (value) => {
    carried.value = [];
    void load(value);
  },
  { immediate: true },
);

const editing = computed(() => quote.value?.current_version.state === "draft" && !quotes.readOnly);
// Si la suscripción termina mientras se edita, la ficha enseña lo último guardado, no lo que había
// al abrir.
watch(
  () => quotes.readOnly,
  (readOnly) => {
    if (readOnly && quote.value?.current_version.state === "draft") void load(id.value);
  },
);

function reopen(lost: LostItem[] = []) {
  carried.value = lost;
  void load(id.value);
}
</script>

<template>
  <QuoteStateAlerts
    v-if="state !== 'ready' || !quote"
    :state="state === 'ready' ? 'loading' : state"
    @retry="load(id)"
  />
  <QuoteEditor
    v-else-if="editing"
    :key="`${quote.id}-${quote.current_version.id}`"
    :quote="quote"
    :lost="carried"
    @refresh="reopen"
  />
  <!-- La clave no lleva el estado: al aceptar o rechazar, la misma ficha lo anuncia. -->
  <QuoteDetail
    v-else
    :key="quote.id"
    :quote="quote"
    :version="quote.current_version"
    @updated="quote = $event"
    @refresh="load(id, undefined, true)"
  />
</template>
