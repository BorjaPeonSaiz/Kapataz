<script setup lang="ts">
// Listado de facturas (docs/08 §7, RF-FA-06, RF-FA-14): aviso de vencidas, búsqueda y filtro en
// la URL, «Ver más» por cursor y los estados de carga, vacío, error, sin conexión y solo lectura.
// «Exportar» abre la hoja del libro (RF-FA-09).
// El orden lo da el servidor: borradores primero y después las emitidas, de la más reciente.
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import FilterChips from "@/components/list/FilterChips.vue";
import ListResults from "@/components/list/ListResults.vue";
import ListSearch from "@/components/list/ListSearch.vue";
import { useCursorList } from "@/components/list/useCursorList";
import { useListQuery } from "@/components/list/useListQuery";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import { listQuotes } from "@/features/quotes/api";
import { useQuotesStore } from "@/stores/quotes";
import { listInvoices, type InvoiceCounts, type InvoiceSummary, type ListState } from "./api";
import ExportSheet from "./ExportSheet.vue";
import InvoiceCard from "./InvoiceCard.vue";
import OverdueNotice from "./OverdueNotice.vue";
import { FILTER_KEYS, isListState } from "./status";

const { t } = useI18n();
const store = useQuotesStore();
const list = useCursorList<InvoiceSummary, InvoiceCounts, { state: ListState; q: string }>(
  (params, cursor) => listInvoices({ ...params, cursor }),
);
const { filter, query, search, emptyKind, setFilter, applySearch, clearSearch, reload } =
  useListQuery({ isFilter: isListState, load: (state, q) => void list.load({ state, q }) });

const readOnly = computed(() => store.readOnly);
const hasAccepted = ref(false);
// Se exporta también sin suscripción (RN-12).
const exportOpen = ref(false);

const total = computed(() => list.counts.value?.[filter.value] ?? null);
const filters = computed(() => {
  const keys: ListState[] = [...FILTER_KEYS];
  // «Hay que devolver» va en su propia fila, solo si hay alguna.
  if ((list.counts.value?.refund_due ?? 0) > 0 || filter.value === "refund_due") {
    keys.push("refund_due");
  }
  return keys.map((key) => ({
    key,
    label: t(`invoices.list.filter.${key}`),
    count: list.counts.value?.[key],
    ownRow: key === "refund_due",
  }));
});
const emptyFilterText = computed(() =>
  t("invoices.list.empty.filter", { status: t(`invoices.list.filter.${filter.value}`) }),
);

// Sin ninguna factura, se ofrece facturar un presupuesto aceptado si lo hay.
watch(
  () => list.empty.value && emptyKind.value === "none",
  async (none) => {
    if (!none) return;
    const r = await listQuotes({ status: ["accepted", "partially_invoiced"], limit: 1 });
    hasAccepted.value = r.ok && r.data.items.length > 0;
  },
);
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-28 lg:pb-4">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h1 class="font-display text-2xl text-text">{{ t("invoices.list.title") }}</h1>
      <div class="flex flex-wrap gap-2">
        <BaseButton variant="secondary" @click="exportOpen = true">
          {{ t("invoices.export.action") }}
        </BaseButton>
        <LinkButton
          v-if="!readOnly"
          :to="{ name: 'invoice-new' }"
          size="lg"
          class="hidden lg:inline-flex"
        >
          {{ t("invoices.list.new") }}
        </LinkButton>
      </div>
    </header>

    <BaseAlert v-if="readOnly" tone="info" :title="t('invoices.readOnly')" quiet />
    <OverdueNotice />

    <ListSearch
      v-model="search"
      :label="t('invoices.list.search')"
      :placeholder="t('invoices.list.searchPlaceholder')"
      :clear-label="t('invoices.list.searchClear')"
      @apply="applySearch"
      @clear="clearSearch"
    />
    <FilterChips
      :label="t('invoices.list.filter.label')"
      :options="filters"
      :active="filter"
      @select="setFilter"
    />
    <ListResults
      :list="list"
      scope="invoices.list"
      :total="total"
      :offline-text="t('invoices.list.offline')"
      :empty-kind="emptyKind"
      :empty-filter-text="emptyFilterText"
      :query="query"
      @retry="reload"
      @show-all="setFilter('all')"
      @clear-search="clearSearch"
    >
      <template #empty>
        <h2 class="font-display text-xl text-text">{{ t("invoices.list.empty.title") }}</h2>
        <div v-if="!readOnly" class="flex flex-wrap justify-center gap-2">
          <LinkButton :to="{ name: 'invoice-new' }" size="lg">
            {{ t("invoices.list.empty.create") }}
          </LinkButton>
          <LinkButton
            v-if="hasAccepted"
            :to="{ name: 'quotes', query: { estado: 'accepted' } }"
            variant="secondary"
          >
            {{ t("invoices.list.empty.fromQuote") }}
          </LinkButton>
        </div>
        <DemoTryButton />
      </template>
      <template #default="{ item }"><InvoiceCard :invoice="item" /></template>
    </ListResults>

    <ExportSheet v-if="exportOpen" @close="exportOpen = false" />

    <StickyBar v-if="!readOnly" class="lg:hidden">
      <LinkButton :to="{ name: 'invoice-new' }" size="lg" block>
        {{ t("invoices.list.new") }}
      </LinkButton>
    </StickyBar>
  </main>
</template>
