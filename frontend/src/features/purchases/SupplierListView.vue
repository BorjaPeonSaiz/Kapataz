<script setup lang="ts">
// Proveedores (docs/11 §6.3, RF-CM-02): se entra desde Compras para corregir, fusionar o borrar uno.
// El servidor da 20 como mucho: a los demás se llega buscando.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { failedState } from "@/api/result";
import BaseField from "@/components/base/BaseField.vue";
import LoadState from "@/components/base/LoadState.vue";
import { useQuotesStore } from "@/stores/quotes";
import { searchSuppliers, type Supplier } from "./api";

const SEARCH_DELAY_MS = 250;
const MAX_RESULTS = 20;

const { t } = useI18n();
const store = useQuotesStore();
const state = ref<"loading" | "ready" | "error" | "offline">("loading");
const items = ref<Supplier[]>([]);
const text = ref("");
/** La búsqueda a la que corresponde lo que se enseña. */
const shown = ref("");
let timer: ReturnType<typeof setTimeout> | undefined;
let seq = 0;

async function load() {
  const mine = ++seq;
  const wanted = text.value.trim();
  // Con la lista a la vista no se vuelve al esqueleto por cada letra.
  if (state.value !== "ready") state.value = "loading";
  const r = store.observe(await searchSuppliers(wanted));
  if (mine !== seq) return;
  if (!r.ok) {
    state.value = failedState(r);
    return;
  }
  items.value = r.data.items;
  shown.value = wanted;
  state.value = "ready";
}
watch(text, () => {
  clearTimeout(timer);
  timer = setTimeout(load, SEARCH_DELAY_MS);
});
onMounted(load);
onBeforeUnmount(() => clearTimeout(timer));

const announcement = computed(() =>
  state.value === "ready"
    ? t("suppliers.results", { count: items.value.length }, items.value.length)
    : "",
);
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="{ name: 'purchases' }"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ t("purchases.title") }}
      </RouterLink>
      <h1 class="font-display text-2xl text-text">{{ t("suppliers.title") }}</h1>
    </header>

    <BaseField
      v-model="text"
      type="search"
      :label="t('suppliers.search')"
      autocomplete="off"
      :maxlength="120"
    />
    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ announcement }}</p>

    <LoadState
      v-if="state !== 'ready'"
      :state="state"
      :loading="t('suppliers.loading')"
      :error="t('suppliers.error')"
      @retry="load"
    />
    <p v-else-if="items.length === 0" class="py-8 text-center text-text">
      {{ shown ? t("suppliers.emptySearch", { query: shown }) : t("suppliers.empty") }}
    </p>
    <template v-else>
      <ul class="flex flex-col gap-2" :aria-label="t('suppliers.title')">
        <li v-for="supplier in items" :key="supplier.id">
          <RouterLink
            :to="{ name: 'supplier', params: { id: supplier.id } }"
            class="focus-ring flex min-h-14 flex-col justify-center rounded-md border border-border bg-surface p-3 no-underline"
            data-testid="supplier-row"
          >
            <span class="break-words font-semibold text-text">{{ supplier.name }}</span>
            <span class="text-sm text-muted">{{ supplier.tax_id ?? t("suppliers.noTaxId") }}</span>
          </RouterLink>
        </li>
      </ul>
      <p v-if="items.length >= MAX_RESULTS" class="text-sm text-muted">
        {{ t("suppliers.capped", { count: MAX_RESULTS }) }}
      </p>
    </template>
  </main>
</template>
