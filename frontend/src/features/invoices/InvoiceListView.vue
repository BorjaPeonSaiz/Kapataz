<script setup lang="ts">
// Listado de facturas (docs/08 §7, RF-FA-06, RF-FA-14): aviso de vencidas, búsqueda y filtro en
// la URL, «Ver más» por cursor y los estados de carga, vacío, error, sin conexión y solo lectura.
// «Exportar» abre la hoja del libro (RF-FA-09).
// El orden lo da el servidor: borradores primero y después las emitidas, de la más reciente.
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import { listQuotes } from "@/features/quotes/api";
import { useQuotesStore } from "@/stores/quotes";
import type { ListState } from "./api";
import ExportSheet from "./ExportSheet.vue";
import InvoiceCard from "./InvoiceCard.vue";
import OverdueNotice from "./OverdueNotice.vue";
import { FILTER_KEYS, isListState } from "./status";
import { useInvoiceList } from "./useInvoiceList";

const SEARCH_DELAY_MS = 400;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const store = useQuotesStore();
const list = useInvoiceList();

const filter = computed<ListState>(() =>
  isListState(route.query.estado) ? route.query.estado : "all",
);
const query = computed(() => (typeof route.query.q === "string" ? route.query.q : ""));
const search = ref(query.value);
const listEl = ref<HTMLElement | null>(null);
const readOnly = computed(() => store.readOnly);
const hasAccepted = ref(false);
// Se exporta también sin suscripción (RN-12).
const exportOpen = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;

// «Hay que devolver» va en su propia fila, solo si hay alguna.
const filterKeys = computed<ListState[]>(() => {
  const keys: ListState[] = [...FILTER_KEYS];
  if ((list.counts.value?.refund_due ?? 0) > 0 || filter.value === "refund_due") {
    keys.push("refund_due");
  }
  return keys;
});

function go(next: { estado?: ListState; q?: string }) {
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
  if (!list.nextCursor.value) {
    (listEl.value?.querySelectorAll("a")[before] as HTMLElement | undefined)?.focus();
  }
}

const total = computed(() => list.counts.value?.[filter.value] ?? null);
const announcement = computed(() => {
  if (list.loading.value && !list.loaded.value) return t("invoices.list.loading");
  if (!list.loaded.value || total.value === null) return "";
  return t("invoices.list.count", { count: total.value }, total.value);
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

// Sin ninguna factura, se ofrece facturar un presupuesto aceptado si lo hay.
watch(
  () => showEmpty.value && emptyKind.value === "none",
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

    <BaseField
      v-model="search"
      type="search"
      :label="t('invoices.list.search')"
      :placeholder="t('invoices.list.searchPlaceholder')"
      autocomplete="off"
      @keydown.enter.prevent="applySearch"
    />
    <div v-if="search" class="-mt-2">
      <BaseButton variant="ghost" @click="clearSearch">{{
        t("invoices.list.searchClear")
      }}</BaseButton>
    </div>

    <div role="group" :aria-label="t('invoices.list.filter.label')" class="flex flex-wrap gap-2">
      <button
        v-for="key in filterKeys"
        :key="key"
        type="button"
        :aria-pressed="filter === key"
        class="focus-ring min-h-11 rounded-full border-2 px-4"
        :class="[
          filter === key
            ? 'border-primary bg-primary text-on-primary'
            : 'border-border-strong bg-surface-alt text-text',
          key === 'refund_due' ? 'basis-full sm:basis-auto' : '',
        ]"
        @click="go({ estado: key })"
      >
        {{ t(`invoices.list.filter.${key}`) }}
        <span v-if="list.counts.value" class="num">({{ list.counts.value[key] }})</span>
      </button>
    </div>

    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ announcement }}</p>
    <p
      v-if="list.loaded.value && total !== null && !showEmpty"
      class="text-sm text-muted"
      aria-hidden="true"
    >
      {{ t("invoices.list.count", { count: total }, total) }}
    </p>

    <BaseAlert
      v-if="list.problem.value === 'offline'"
      tone="warning"
      :title="t('invoices.list.offline')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="list.load(filter, query)">
          {{ t("invoices.list.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else-if="list.problem.value" tone="danger" :title="t('invoices.list.error.title')">
      {{ t("invoices.list.error.body") }}
      <template #actions>
        <BaseButton variant="secondary" @click="list.load(filter, query)">
          {{ t("invoices.list.retry") }}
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
      </template>
      <template v-else-if="emptyKind === 'filter'">
        <p class="text-text">
          {{ t("invoices.list.empty.filter", { status: t(`invoices.list.filter.${filter}`) }) }}
        </p>
        <BaseButton variant="secondary" @click="go({ estado: 'all' })">
          {{ t("invoices.list.empty.showAll") }}
        </BaseButton>
      </template>
      <template v-else>
        <p class="text-text">{{ t("invoices.list.empty.search", { query }) }}</p>
        <BaseButton variant="secondary" @click="clearSearch">
          {{ t("invoices.list.empty.searchClear") }}
        </BaseButton>
      </template>
    </section>

    <ul
      v-else-if="list.items.value.length"
      ref="listEl"
      class="flex flex-col gap-2"
      :aria-label="t('invoices.list.results')"
      :aria-busy="list.loading.value || undefined"
    >
      <li v-for="inv in list.items.value" :key="inv.id">
        <InvoiceCard :invoice="inv" />
      </li>
    </ul>

    <BaseButton
      v-if="list.nextCursor.value"
      variant="secondary"
      :loading="list.loadingMore.value"
      @click="loadMore"
    >
      {{ t("invoices.list.more") }}
    </BaseButton>

    <ExportSheet v-if="exportOpen" @close="exportOpen = false" />

    <StickyBar v-if="!readOnly" class="lg:hidden">
      <LinkButton :to="{ name: 'invoice-new' }" size="lg" block>
        {{ t("invoices.list.new") }}
      </LinkButton>
    </StickyBar>
  </main>
</template>
