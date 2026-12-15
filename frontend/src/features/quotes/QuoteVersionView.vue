<script setup lang="ts">
// /presupuestos/:id/versiones/:n: una versión concreta en solo lectura (docs/07 §7.3). Si esa
// versión es el borrador, se abre el editor.
import { computed, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import QuoteDetail from "./QuoteDetail.vue";
import QuoteStateAlerts from "./QuoteStateAlerts.vue";
import { useLoadQuote } from "./useLoadQuote";

const route = useRoute();
const router = useRouter();
const { quote, version, state, load } = useLoadQuote();

const id = computed(() => String(route.params.id));
const n = computed(() => Number(route.params.n));
async function reload() {
  await load(id.value, n.value);
  if (state.value === "ready" && version.value?.state === "draft") {
    await router.replace({ name: "quote", params: { id: id.value } });
  }
}
watch([id, n], () => void reload(), { immediate: true });

const goQuote = () => router.push({ name: "quote", params: { id: id.value } });
</script>

<template>
  <QuoteStateAlerts
    v-if="state !== 'ready' || !quote || !version"
    :state="state === 'ready' ? 'loading' : state"
    @retry="reload"
  />
  <QuoteDetail
    v-else
    :key="`${quote.id}-${version.id}-${quote.lock_version}`"
    :quote="quote"
    :version="version"
    @updated="goQuote"
    @refresh="reload"
  />
</template>
