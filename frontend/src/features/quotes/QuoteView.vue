<script setup lang="ts">
// /presupuestos/:id (docs/07 §3.1): el editor si la versión actual es un borrador y la ficha de
// solo lectura en el resto de estados. En solo lectura (RN-12) el editor no se abre.
import { computed, watch } from "vue";
import { useRoute } from "vue-router";
import { useQuotesStore } from "@/stores/quotes";
import QuoteDetail from "./QuoteDetail.vue";
import QuoteEditor from "./QuoteEditor.vue";
import QuoteStateAlerts from "./QuoteStateAlerts.vue";
import { useLoadQuote } from "./useLoadQuote";

const route = useRoute();
const quotes = useQuotesStore();
const { quote, state, load } = useLoadQuote();

const id = computed(() => String(route.params.id));
watch(id, (value) => void load(value), { immediate: true });

const editing = computed(() => quote.value?.current_version.state === "draft" && !quotes.readOnly);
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
    @refresh="load(id)"
  />
  <QuoteDetail
    v-else
    :key="`${quote.id}-${quote.status}-${quote.lock_version}`"
    :quote="quote"
    :version="quote.current_version"
    @updated="quote = $event"
    @refresh="load(id)"
  />
</template>
