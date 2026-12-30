<script setup lang="ts">
// Listado de presupuestos (docs/07 §4, RF-PR-01): filtros por estado y búsqueda en la URL,
// «Ver más» por cursor, y los estados de carga, vacío, error, sin conexión y solo lectura.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import FilterChips from "@/components/list/FilterChips.vue";
import ListResults from "@/components/list/ListResults.vue";
import ListSearch from "@/components/list/ListSearch.vue";
import { useListQuery } from "@/components/list/useListQuery";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import { useQuotesStore } from "@/stores/quotes";
import QuoteCard from "./QuoteCard.vue";
import { FILTER_KEYS, isFilterKey } from "./status";
import { useQuoteList } from "./useQuoteList";

const { t } = useI18n();
const quotes = useQuotesStore();
const list = useQuoteList();
const { filter, query, search, emptyKind, setFilter, applySearch, clearSearch, reload } =
  useListQuery({ isFilter: isFilterKey, load: (f, q) => void list.load({ filter: f, q }) });

const readOnly = computed(() => quotes.readOnly);
const total = computed(() => list.filterCounts.value?.[filter.value] ?? null);
const filters = computed(() =>
  FILTER_KEYS.map((key) => ({
    key,
    label: t(`quotes.list.filter.${key}`),
    count: list.filterCounts.value?.[key],
  })),
);
const emptyFilterText = computed(() =>
  t("quotes.list.empty.filter", { status: t(`quotes.list.filterPlural.${filter.value}`) }),
);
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

    <ListSearch
      v-model="search"
      :label="t('quotes.list.search')"
      :placeholder="t('quotes.list.searchPlaceholder')"
      :clear-label="t('quotes.list.searchClear')"
      @apply="applySearch"
      @clear="clearSearch"
    />
    <FilterChips
      :label="t('quotes.list.filter.label')"
      :options="filters"
      :active="filter"
      @select="setFilter"
    />
    <ListResults
      :list="list"
      scope="quotes.list"
      :total="total"
      :offline-text="t('quotes.offline.title')"
      :empty-kind="emptyKind"
      :empty-filter-text="emptyFilterText"
      :query="query"
      @retry="reload"
      @show-all="setFilter('all')"
      @clear-search="clearSearch"
    >
      <template #empty>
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
        <DemoTryButton />
      </template>
      <template #default="{ item }"><QuoteCard :quote="item" /></template>
    </ListResults>

    <StickyBar v-if="!readOnly" class="lg:hidden">
      <LinkButton :to="{ name: 'quote-new' }" size="lg" block>
        {{ t("quotes.list.new") }}
      </LinkButton>
    </StickyBar>
  </main>
</template>
