<script setup lang="ts">
// Catálogo de conceptos (docs/07 §9, RF-CF-02): lista alfabética con activos y archivados,
// búsqueda, alta y edición en hoja, y archivar sin borrar (con «Deshacer»).
// Las sugerencias del histórico (§9.4) van entre el filtro y la lista, solo en «Activos».
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { problemMessageKey } from "@/api/problem";
import { failedState } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LoadState from "@/components/base/LoadState.vue";
import BaseField from "@/components/base/BaseField.vue";
import SupportText from "@/components/base/SupportText.vue";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import { formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { archiveCatalogItem, listCatalogItems, restoreCatalogItem, type CatalogItem } from "./api";
import CatalogItemSheet from "./CatalogItemSheet.vue";
import CatalogSuggestions from "./CatalogSuggestions.vue";

const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const quotes = useQuotesStore();

const view = ref<"active" | "archived">("active");
const search = ref("");
const query = ref("");
const items = ref<CatalogItem[]>([]);
const loading = ref(true);
const loaded = ref(false);
const problem = ref<"error" | "offline" | null>(null);
const sheet = ref<{ item: CatalogItem | null } | null>(null);
const note = ref<{ kind: "archived" | "restored"; item: CatalogItem } | null>(null);
const live = ref("");
const failure = ref("");
const title = ref<HTMLElement | null>(null);
const list = ref<HTMLElement | null>(null);
const suggestions = ref<InstanceType<typeof CatalogSuggestions> | null>(null);
const suggestionsOpen = ref(false);
let seq = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

const readOnly = computed(() => quotes.readOnly);
const sorted = computed(() =>
  [...items.value].sort((a, b) =>
    a.concept.localeCompare(b.concept, "es", { sensitivity: "base" }),
  ),
);
const empty = computed(
  () => loaded.value && !loading.value && !problem.value && items.value.length === 0,
);
const emptyKind = computed(() =>
  query.value ? "search" : view.value === "archived" ? "archived" : "none",
);
const announcement = computed(() =>
  loaded.value
    ? t("catalog.count", { count: items.value.length }, items.value.length)
    : t("catalog.loading"),
);

async function load() {
  const mine = ++seq;
  loading.value = true;
  problem.value = null;
  const r = quotes.observe(
    await listCatalogItems({ archived: view.value === "archived", q: query.value }),
  );
  if (mine !== seq) return;
  loading.value = false;
  if (r.ok) {
    items.value = r.data.items;
    loaded.value = true;
    // Sin catálogo, las sugerencias son lo primero que sirve: se abren solas (docs/07 §9.1).
    if (!r.data.items.length && !query.value && view.value === "active") {
      suggestionsOpen.value = true;
    }
  } else problem.value = failedState(r);
}

watch(search, () => {
  clearTimeout(timer);
  timer = setTimeout(() => {
    query.value = search.value.trim();
  }, SEARCH_DELAY_MS);
});
watch(
  [view, query],
  () => {
    live.value = ""; // el aviso anterior ya se ha leído: ahora toca el recuento nuevo
    void load();
  },
  { immediate: true },
);
onBeforeUnmount(() => clearTimeout(timer));

function setView(next: "active" | "archived") {
  view.value = next;
  note.value = null;
}

async function focusEdit(id: string) {
  await nextTick();
  list.value?.querySelector<HTMLElement>(`[data-item-id="${id}"] [data-action="edit"]`)?.focus();
}

async function onSaved(item: CatalogItem) {
  sheet.value = null;
  await load();
  await focusEdit(item.id);
}

async function onSuggestionAdded(item: CatalogItem, last: boolean) {
  note.value = null;
  // Con una búsqueda puesta, el concepto nuevo podría no salir en la lista.
  clearTimeout(timer);
  search.value = "";
  query.value = "";
  await nextTick(); // que el cambio de búsqueda no lance después otra carga
  await load();
  if (last) title.value?.focus();
  else await focusEdit(item.id);
}

async function archive(item: CatalogItem) {
  failure.value = "";
  const r = quotes.observe(await archiveCatalogItem(item.id));
  if (!r.ok) {
    failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  note.value = { kind: "archived", item };
  live.value = t("catalog.archived", { name: item.concept });
  await load();
  title.value?.focus();
}

async function restore(item: CatalogItem, undo = false) {
  failure.value = "";
  const r = quotes.observe(await restoreCatalogItem(item.id));
  if (!r.ok) {
    failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  note.value = undo ? null : { kind: "restored", item };
  live.value = t("catalog.restored", { name: item.concept });
  await load();
  if (undo) title.value?.focus();
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="{ name: 'quotes' }"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ t("catalog.back") }}
      </RouterLink>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h1 ref="title" tabindex="-1" class="font-display text-2xl text-text outline-none">
          {{ t("catalog.title") }}
        </h1>
        <BaseButton v-if="!readOnly" size="lg" @click="sheet = { item: null }">
          {{ t("catalog.add") }}
        </BaseButton>
      </div>
    </header>

    <BaseAlert v-if="readOnly" tone="info" :title="t('catalog.readOnly')" quiet />
    <BaseAlert v-if="failure" tone="danger" :title="t('catalog.actionError')">
      <SupportText :text="failure" />
    </BaseAlert>

    <BaseField
      v-model="search"
      type="search"
      :label="t('catalog.search')"
      autocomplete="off"
      @keydown.enter.prevent="query = search.trim()"
    />

    <div role="group" :aria-label="t('catalog.filter.label')" class="flex flex-wrap gap-2">
      <button
        v-for="key in ['active', 'archived'] as const"
        :key="key"
        type="button"
        :aria-pressed="view === key"
        class="focus-ring min-h-11 rounded-full border-2 px-4"
        :class="
          view === key
            ? 'border-primary bg-primary text-on-primary'
            : 'border-border-strong bg-surface-alt text-text'
        "
        @click="setView(key)"
      >
        {{ t(`catalog.filter.${key}`) }}
      </button>
    </div>

    <CatalogSuggestions
      v-if="view === 'active'"
      ref="suggestions"
      v-model:open="suggestionsOpen"
      :readonly="readOnly"
      @added="onSuggestionAdded"
      @emptied="title?.focus()"
      @announce="(text) => (live = text)"
    />

    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">
      {{ live || announcement }}
    </p>

    <BaseAlert
      v-if="note"
      tone="info"
      quiet
      :title="
        t(note.kind === 'archived' ? 'catalog.archived' : 'catalog.restored', {
          name: note.item.concept,
        })
      "
    >
      <template v-if="note.kind === 'archived' && !readOnly" #actions>
        <BaseButton write variant="secondary" @click="restore(note.item, true)">{{
          t("catalog.undo")
        }}</BaseButton>
      </template>
    </BaseAlert>

    <LoadState
      v-if="problem || (loading && !loaded)"
      :state="problem ?? 'loading'"
      :loading="t('catalog.loading')"
      :error="t('catalog.error')"
      @retry="load"
    >
      <div class="flex flex-col gap-2">
        <div
          v-for="n in 4"
          :key="n"
          class="h-20 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
        />
      </div>
    </LoadState>

    <section v-else-if="empty" class="flex flex-col items-center gap-3 py-8 text-center">
      <template v-if="emptyKind === 'none'">
        <h2 class="font-display text-xl text-text">{{ t("catalog.empty.title") }}</h2>
        <p class="text-text">{{ t("catalog.empty.body") }}</p>
        <BaseButton v-if="!readOnly" size="lg" @click="sheet = { item: null }">{{
          t("catalog.add")
        }}</BaseButton>
        <BaseButton
          v-if="suggestions?.hasSuggestions"
          variant="secondary"
          @click="suggestions?.reveal()"
          >{{ t("catalog.suggest.see") }}</BaseButton
        >
        <DemoTryButton />
      </template>
      <template v-else-if="emptyKind === 'archived'">
        <p class="text-text">{{ t("catalog.empty.archived") }}</p>
        <BaseButton variant="secondary" @click="setView('active')">
          {{ t("catalog.empty.showActive") }}
        </BaseButton>
      </template>
      <template v-else>
        <p class="text-text">{{ t("catalog.empty.search", { query }) }}</p>
        <BaseButton variant="secondary" @click="search = ''">
          {{ t("catalog.empty.searchClear") }}
        </BaseButton>
      </template>
    </section>

    <ul v-else ref="list" class="flex flex-col gap-2" :aria-label="t('catalog.title')">
      <li
        v-for="item in sorted"
        :key="item.id"
        :data-item-id="item.id"
        class="flex flex-col gap-2 rounded-md border border-border-strong bg-surface p-3"
      >
        <div class="flex flex-col gap-1">
          <p class="break-words font-semibold text-text">{{ item.concept }}</p>
          <p class="flex flex-wrap items-center gap-2 text-text">
            <span class="num">
              {{
                t("catalog.item.price", {
                  price: formatMoney(item.reference_price),
                  unit: item.unit,
                })
              }}
            </span>
            <span
              v-if="item.is_material"
              class="inline-flex items-center gap-1 rounded-full border border-border-strong bg-surface-alt px-2 text-sm"
              data-testid="material-tag"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                <path d="M10 2 2 6l8 4 8-4-8-4ZM3.4 9.1 2 9.8l8 4 8-4-1.4-.7L10 12.4 3.4 9.1Z" />
              </svg>
              {{ t("catalog.item.material") }}
            </span>
          </p>
        </div>
        <div v-if="!readOnly" class="flex flex-wrap gap-2">
          <BaseButton
            variant="secondary"
            data-action="edit"
            :aria-label="t('catalog.item.editLabel', { name: item.concept })"
            @click="sheet = { item }"
          >
            {{ t("catalog.item.edit") }}
          </BaseButton>
          <BaseButton
            v-if="view === 'active'"
            write
            variant="secondary"
            data-action="archive"
            :aria-label="t('catalog.item.archiveLabel', { name: item.concept })"
            @click="archive(item)"
          >
            {{ t("catalog.item.archive") }}
          </BaseButton>
          <BaseButton
            v-else
            write
            variant="secondary"
            data-action="restore"
            :aria-label="t('catalog.item.restoreLabel', { name: item.concept })"
            @click="restore(item)"
          >
            {{ t("catalog.item.restore") }}
          </BaseButton>
        </div>
      </li>
    </ul>

    <CatalogItemSheet v-if="sheet" :item="sheet.item" @saved="onSaved" @cancel="sheet = null" />
  </main>
</template>
