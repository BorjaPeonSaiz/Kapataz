<script setup lang="ts">
// Compras (docs/10 §8, RF-CM-01): lo que se ha comprado en un periodo, con su total y con filtros
// por proveedor y clase. Solo suman las facturas, y lo calcula el servidor (RN-16).
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ApiResult } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import FilterChips from "@/components/list/FilterChips.vue";
import ListResults from "@/components/list/ListResults.vue";
import { useCursorList } from "@/components/list/useCursorList";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import { useQuotesStore } from "@/stores/quotes";
import { listPurchases, type Purchase, type PurchaseFilter, type PurchaseTotals } from "./api";
import PurchaseCard from "./PurchaseCard.vue";
import SupplierFilter from "./SupplierFilter.vue";
import { KINDS, PERIODS, usePurchaseQuery, type KindFilter, type Period } from "./usePurchaseQuery";

/** Lo que se sabe además de la página: el total y si hay alguna compra sin filtrar. */
type Extra = { totals: PurchaseTotals | null; any: boolean };
type Page = { items: Purchase[]; next_cursor: string | null; counts: Extra };
// Al escribir una fecha a mano, cada cifra es un valor válido: se espera a la última.
const DATES_DELAY_MS = 400;

const { t } = useI18n();
const store = useQuotesStore();
const query = usePurchaseQuery();
const { period, kind, supplierId, start, end, filter } = query;

const list = useCursorList<Purchase, Extra, PurchaseFilter>(
  async (params, cursor): Promise<ApiResult<Page>> => {
    const r = await listPurchases({ ...params, ...(cursor ? { cursor } : {}) });
    if (!r.ok) return r;
    const { items, next_cursor } = r.data;
    // Las páginas siguientes no repiten el total.
    const totals = r.data.totals ?? list.counts.value?.totals ?? null;
    let any = true;
    if (!cursor && items.length === 0) {
      // Vacío: ¿no hay ninguna compra, o no las hay con estos filtros?
      const all = await listPurchases({ limit: 1 });
      any = !all.ok || all.data.items.length > 0;
    }
    return { ok: true, data: { items, next_cursor, counts: { totals, any } } };
  },
);

const readOnly = computed(() => store.readOnly);
/** Hay filtros nuevos y aún no se han pedido. */
const waiting = ref(false);
const reload = () => {
  waiting.value = false;
  if (filter.value) void list.load(filter.value);
};
let timer: ReturnType<typeof setTimeout> | undefined;
watch(
  () => JSON.stringify(filter.value),
  (_, before) => {
    clearTimeout(timer);
    if (before !== undefined && period.value === "range") {
      waiting.value = true;
      timer = setTimeout(reload, DATES_DELAY_MS);
    } else reload();
  },
  { immediate: true },
);
onBeforeUnmount(() => clearTimeout(timer));

const chips = computed(() =>
  (["all", ...KINDS] as KindFilter[]).map((key) => ({ key, label: t(`purchases.filter.${key}`) })),
);
const emptyKind = computed(() => (list.counts.value?.any === false ? "none" : "filter"));
// Con un fallo o sin compras no se enseña: sería el total de otra cosa.
const totals = computed(() =>
  list.problem.value || list.empty.value ? null : (list.counts.value?.totals ?? null),
);
/** Los importes que hay son de los filtros anteriores: se ocultan, sin mover lo de debajo. */
const stale = computed(() => waiting.value || list.loading.value);
const knownSupplier = computed(
  () => list.items.value.find((p) => p.supplier.id === supplierId.value)?.supplier.name,
);
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h1 class="font-display text-2xl text-text">{{ t("purchases.title") }}</h1>
      <LinkButton :to="{ name: 'suppliers' }" variant="secondary">
        {{ t("suppliers.title") }}
      </LinkButton>
    </div>
    <BaseAlert v-if="readOnly" tone="info" :title="t('purchases.readOnly')" quiet />

    <div class="grid gap-3 sm:grid-cols-2">
      <SupplierFilter
        :supplier-id="supplierId"
        :known-name="knownSupplier"
        @select="query.setSupplier"
      />
      <div class="flex flex-col gap-1">
        <label for="purchases-period" class="text-sm font-medium text-text">
          {{ t("purchases.period.label") }}
        </label>
        <select
          id="purchases-period"
          :value="period"
          class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
          @change="query.setPeriod(($event.target as HTMLSelectElement).value as Period)"
        >
          <option v-for="p in PERIODS" :key="p" :value="p">{{ t(`purchases.period.${p}`) }}</option>
        </select>
      </div>
      <template v-if="period === 'range'">
        <BaseField
          type="date"
          :label="t('purchases.period.start')"
          :model-value="start"
          @update:model-value="query.setStart"
        />
        <BaseField
          type="date"
          :label="t('purchases.period.end')"
          :model-value="end"
          :error="filter ? undefined : t('purchases.period.invalid')"
          @update:model-value="query.setEnd"
        />
      </template>
    </div>
    <FilterChips
      :label="t('purchases.filter.label')"
      :options="chips"
      :active="kind"
      @select="query.setKind"
    />

    <template v-if="filter">
      <section
        v-if="totals"
        aria-labelledby="purchases-totals"
        class="flex flex-col gap-1 rounded-md bg-surface-alt p-3 text-text"
        data-testid="purchase-totals"
      >
        <h2 id="purchases-totals" class="font-display text-lg">
          {{ t("purchases.totals.title") }}
        </h2>
        <div
          role="status"
          aria-atomic="true"
          class="flex flex-col gap-1"
          :class="stale ? 'invisible' : ''"
          data-testid="purchase-amounts"
        >
          <p>
            {{ t("purchases.totals.count", { count: totals.invoice_count }, totals.invoice_count) }}
          </p>
          <p>
            {{ t("purchases.totals.base") }} <SignedAmount :value="totals.base" /> ·
            {{ t("purchases.totals.tax") }} <SignedAmount :value="totals.tax" />
          </p>
          <p class="text-lg font-bold">
            {{ t("purchases.totals.total") }} <SignedAmount :value="totals.total" />
          </p>
        </div>
        <p class="text-sm text-muted">{{ t("purchases.totals.note") }}</p>
      </section>

      <ListResults
        :list="list"
        scope="purchases"
        :total="null"
        :offline-text="t('purchases.offline')"
        :empty-kind="emptyKind"
        :empty-filter-text="t('purchases.empty.filter')"
        query=""
        @retry="reload"
        @show-all="query.showAll"
      >
        <template #empty>
          <h2 class="font-display text-xl text-text">{{ t("purchases.empty.title") }}</h2>
          <p class="text-text">{{ t("purchases.empty.body") }}</p>
          <LinkButton :to="{ name: 'documents' }" size="lg">
            {{ t("purchases.empty.action") }}
          </LinkButton>
          <DemoTryButton />
        </template>
        <template #default="{ item }"><PurchaseCard :purchase="item" /></template>
      </ListResults>
    </template>
  </main>
</template>
