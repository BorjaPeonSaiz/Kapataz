<script setup lang="ts">
// Listado de presupuestos (docs/07 §4, RF-PR-01): filtros por estado y búsqueda en la URL,
// «Ver más» por cursor, y los estados de carga, vacío, error, sin conexión y solo lectura.
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import { useQuotesStore } from "@/stores/quotes";
import QuoteCard from "./QuoteCard.vue";
import { FILTER_KEYS, isFilterKey, type FilterKey } from "./status";
import { useQuoteList } from "./useQuoteList";

const SEARCH_DELAY_MS = 400;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const quotes = useQuotesStore();
const list = useQuoteList();

const filter = computed<FilterKey>(() => {
  const value = route.query.estado;
  return isFilterKey(value) ? value : "all";
});
const query = computed(() => (typeof route.query.q === "string" ? route.query.q : ""));

const search = ref(query.value);
const listEl = ref<HTMLElement | null>(null);
const readOnly = computed(() => quotes.readOnly);
let timer: ReturnType<typeof setTimeout> | undefined;

function go(next: { estado?: FilterKey; q?: string }) {
  const estado = next.estado ?? filter.value;
  const q = (next.q ?? query.value).trim();
  void router.replace({
    query: { ...(estado !== "all" ? { estado } : {}), ...(q ? { q } : {}) },
  });
}

function applySearch() {
  clearTimeout(timer);
  go({ q: search.value });
}

watch(search, () => {
  clearTimeout(timer);
  if (search.value.trim() === query.value) return;
  timer = setTimeout(applySearch, SEARCH_DELAY_MS);
});
onBeforeUnmount(() => clearTimeout(timer));

watch(
  () => [filter.value, query.value] as const,
  ([f, q]) => {
    // La URL guarda el texto sin espacios sobrantes: devolverlo tal cual borraría el que se acaba
    // de escribir entre dos palabras.
    if (search.value.trim() !== q) search.value = q;
    void list.load(f, q);
  },
  { immediate: true },
);

function clearSearch() {
  search.value = "";
  applySearch();
}

async function loadMore() {
  const before = list.items.value.length;
  await list.more();
  await nextTick();
  // El foco se queda en «Ver más» si sigue ahí; si desaparece, pasa al primer elemento nuevo.
  if (!list.nextCursor.value) {
    (listEl.value?.querySelectorAll("a")[before] as HTMLElement | undefined)?.focus();
  }
}

const total = computed(() => list.filterCounts.value?.[filter.value] ?? null);
const announcement = computed(() => {
  if (list.loading.value && !list.loaded.value) return t("quotes.list.loading");
  if (!list.loaded.value || total.value === null) return "";
  return t("quotes.list.count", { count: total.value }, total.value);
});
const showEmpty = computed(
  () =>
    list.loaded.value &&
    !list.loading.value &&
    !list.problem.value &&
    list.items.value.length === 0,
);
const emptyKind = computed(() => {
  if (query.value) return "search";
  if (filter.value !== "all") return "filter";
  return "none";
});
const skeleton = computed(() => list.loading.value && !list.loaded.value);
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-28 lg:pb-4">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h1 class="font-display text-2xl text-text">{{ t("quotes.list.title") }}</h1>
      <div class="flex items-center gap-2">
        <RouterLink
          :to="{ name: 'catalog' }"
          class="focus-ring inline-flex min-h-11 items-center rounded-full px-4 font-semibold"
        >
          <span class="sm:hidden">{{ t("quotes.list.catalog") }}</span>
          <span class="hidden sm:inline">{{ t("quotes.list.catalogLabel") }}</span>
        </RouterLink>
        <LinkButton
          v-if="!readOnly"
          :to="{ name: 'quote-new' }"
          size="lg"
          class="hidden lg:inline-flex"
        >
          {{ t("quotes.list.new") }}
        </LinkButton>
      </div>
    </header>

    <BaseAlert v-if="readOnly" tone="info" :title="t('quotes.readOnly')" quiet />

    <BaseField
      v-model="search"
      type="search"
      :label="t('quotes.list.search')"
      :placeholder="t('quotes.list.searchPlaceholder')"
      autocomplete="off"
      @keydown.enter.prevent="applySearch"
    />
    <div v-if="search" class="-mt-2">
      <BaseButton variant="ghost" @click="clearSearch">{{
        t("quotes.list.searchClear")
      }}</BaseButton>
    </div>

    <div role="group" :aria-label="t('quotes.list.filter.label')" class="flex flex-wrap gap-2">
      <button
        v-for="key in FILTER_KEYS"
        :key="key"
        type="button"
        :aria-pressed="filter === key"
        class="focus-ring min-h-11 rounded-full border-2 px-4"
        :class="
          filter === key
            ? 'border-primary bg-primary text-on-primary'
            : 'border-border-strong bg-surface-alt text-text'
        "
        @click="go({ estado: key })"
      >
        {{ t(`quotes.list.filter.${key}`) }}
        <span v-if="list.filterCounts.value" class="num">({{ list.filterCounts.value[key] }})</span>
      </button>
    </div>

    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ announcement }}</p>
    <p
      v-if="list.loaded.value && total !== null && !showEmpty"
      class="text-sm text-muted"
      aria-hidden="true"
    >
      {{ t("quotes.list.count", { count: total }, total) }}
    </p>

    <BaseAlert
      v-if="list.problem.value === 'offline'"
      tone="warning"
      :title="t('quotes.offline.title')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="list.load(filter, query)">
          {{ t("quotes.list.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else-if="list.problem.value" tone="danger" :title="t('quotes.list.error.title')">
      {{ t("quotes.list.error.body") }}
      <template #actions>
        <BaseButton variant="secondary" @click="list.load(filter, query)">
          {{ t("quotes.list.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>

    <ul v-if="skeleton" :aria-busy="true" class="flex flex-col gap-2" data-testid="skeleton">
      <li
        v-for="n in 5"
        :key="n"
        class="h-20 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
    </ul>

    <section v-else-if="showEmpty" class="flex flex-col items-center gap-3 py-8 text-center">
      <template v-if="emptyKind === 'none'">
        <h2 class="font-display text-xl text-text">{{ t("quotes.list.empty.title") }}</h2>
        <p class="text-text">{{ t("quotes.list.empty.body") }}</p>
        <div v-if="!readOnly" class="flex flex-wrap justify-center gap-2">
          <LinkButton :to="{ name: 'quote-new' }" size="lg">
            {{ t("quotes.list.empty.create") }}
          </LinkButton>
          <LinkButton :to="{ name: 'chat' }" variant="secondary">
            {{ t("quotes.list.empty.assistant") }}
          </LinkButton>
        </div>
      </template>
      <template v-else-if="emptyKind === 'filter'">
        <p class="text-text">
          {{ t("quotes.list.empty.filter", { status: t(`quotes.list.filterPlural.${filter}`) }) }}
        </p>
        <BaseButton variant="secondary" @click="go({ estado: 'all' })">
          {{ t("quotes.list.empty.showAll") }}
        </BaseButton>
      </template>
      <template v-else>
        <p class="text-text">{{ t("quotes.list.empty.search", { query }) }}</p>
        <BaseButton variant="secondary" @click="clearSearch">
          {{ t("quotes.list.empty.searchClear") }}
        </BaseButton>
      </template>
    </section>

    <ul
      v-else-if="list.items.value.length"
      ref="listEl"
      class="flex flex-col gap-2"
      :aria-label="t('quotes.list.results')"
      :aria-busy="list.loading.value || undefined"
    >
      <li v-for="q in list.items.value" :key="q.id">
        <QuoteCard :quote="q" />
      </li>
    </ul>

    <BaseButton
      v-if="list.nextCursor.value"
      variant="secondary"
      :loading="list.loadingMore.value"
      @click="loadMore"
    >
      {{ t("quotes.list.more") }}
    </BaseButton>

    <StickyBar v-if="!readOnly" class="lg:hidden">
      <LinkButton :to="{ name: 'quote-new' }" size="lg" block>
        {{ t("quotes.list.new") }}
      </LinkButton>
    </StickyBar>
  </main>
</template>
