<script setup lang="ts">
// «Sugerencias de tu histórico» (docs/07 §9.4, RF-CF-02): conceptos que se repiten en lo facturado
// y no están en el catálogo. Nada entra sin pulsar «Añadir», y la petición no lleva ninguna cifra:
// el precio lo vuelve a calcular el servidor (RN-02). Sin sugerencias, la sección no existe.
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiFailure } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { UNIT_VALUES, unitChoices, unitLabel } from "@/lib/units";
import { formatMoney, formatNumber } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import {
  acceptCatalogSuggestion,
  dismissCatalogSuggestion,
  listCatalogSuggestions,
  type CatalogItem,
  type CatalogSuggestion,
} from "./api";

const props = defineProps<{ readonly: boolean }>();
const emit = defineEmits<{
  /** Se ha añadido un concepto; `last` si era la última sugerencia. */
  added: [item: CatalogItem, last: boolean];
  /** Se ha descartado la última sugerencia: la sección desaparece. */
  emptied: [];
  announce: [text: string];
}>();
const open = defineModel<boolean>("open", { default: false });
const { t } = useI18n();
const quotes = useQuotesStore();

const suggestions = ref<CatalogSuggestion[]>([]);
// Unidad elegida cuando el histórico no la trae (las facturas emitidas no la guardan).
const units = ref<Record<string, string>>({});
const loading = ref(true);
const problem = ref(false);
const failure = ref("");
const busy = ref("");
const root = ref<HTMLElement | null>(null);

const idOf = (s: CatalogSuggestion) => `${s.concept}|${s.unit ?? ""}`;
const unitOf = (s: CatalogSuggestion) => s.unit ?? units.value[idOf(s)] ?? UNIT_VALUES.ud;
const label = computed(
  () =>
    `${t("catalog.suggest.title")} (${t("catalog.suggest.count", { count: suggestions.value.length }, suggestions.value.length)})`,
);

function priceText(s: CatalogSuggestion): string {
  const price = formatMoney(s.reference_price);
  return s.unit ? t("catalog.item.price", { price, unit: s.unit }) : price;
}
function basisText(s: CatalogSuggestion): string {
  const median = t(
    "quotes.origin.median",
    { count: s.sample_count, min: formatNumber(s.min), max: formatNumber(s.max) },
    s.sample_count,
  );
  if (!s.excluded_count) return median;
  return `${median} · ${t("quotes.origin.excluded", { count: s.excluded_count }, s.excluded_count)}`;
}

async function load() {
  loading.value = true;
  problem.value = false;
  const r = quotes.observe(await listCatalogSuggestions());
  loading.value = false;
  if (r.ok) suggestions.value = r.data.items;
  else problem.value = true;
}
void load();

async function fail(r: ApiFailure) {
  failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  // El histórico o el catálogo han cambiado: lo que se ve ya no vale.
  if (r.type === PROBLEM.suggestionUnavailable || r.type === PROBLEM.catalogItemDuplicate) {
    await load();
  }
}

/** Quita la sugerencia y devuelve la posición en la que estaba. */
function drop(s: CatalogSuggestion): number {
  const index = suggestions.value.findIndex((x) => idOf(x) === idOf(s));
  suggestions.value = suggestions.value.filter((x) => idOf(x) !== idOf(s));
  return index;
}

async function add(s: CatalogSuggestion) {
  if (busy.value || props.readonly) return;
  busy.value = `add:${idOf(s)}`;
  failure.value = "";
  const r = quotes.observe(await acceptCatalogSuggestion(s.concept, unitOf(s)));
  busy.value = "";
  if (!r.ok) return fail(r);
  drop(s);
  emit("announce", t("catalog.suggest.added", { name: r.data.concept }));
  emit("added", r.data, suggestions.value.length === 0);
}

async function dismiss(s: CatalogSuggestion) {
  if (busy.value || props.readonly) return;
  busy.value = `dismiss:${idOf(s)}`;
  failure.value = "";
  const r = quotes.observe(await dismissCatalogSuggestion(s.concept, s.unit));
  busy.value = "";
  if (!r.ok) return fail(r);
  const index = drop(s);
  emit("announce", t("catalog.suggest.dismissed", { name: s.concept }));
  if (!suggestions.value.length) return emit("emptied");
  // El foco pasa a la sugerencia que ocupa su sitio, o a la última.
  await nextTick();
  const rows = root.value?.querySelectorAll<HTMLElement>("[data-action=dismiss]");
  rows?.[Math.min(index, rows.length - 1)]?.focus();
}

async function reveal() {
  open.value = true;
  await nextTick();
  root.value?.querySelector<HTMLElement>("button")?.focus();
}
defineExpose({ reveal, hasSuggestions: computed(() => suggestions.value.length > 0) });
</script>

<template>
  <div ref="root" class="empty:hidden">
    <p v-if="loading && !suggestions.length" role="status" class="text-sm text-muted">
      {{ t("catalog.suggest.loading") }}
    </p>
    <BaseAlert v-else-if="problem" tone="warning" :title="t('catalog.suggest.error')">
      <template #actions>
        <BaseButton variant="secondary" @click="load">{{ t("catalog.suggest.retry") }}</BaseButton>
      </template>
    </BaseAlert>
    <template v-else>
      <BaseAlert v-if="failure" class="mb-2" tone="danger" :title="failure" />
      <BaseDisclosure v-if="suggestions.length" v-model="open" :label="label">
        <ul class="flex flex-col gap-2" :aria-label="t('catalog.suggest.title')">
          <li
            v-for="(s, i) in suggestions"
            :key="idOf(s)"
            class="flex flex-col gap-2 rounded-md border border-dashed border-border-strong bg-surface p-3"
            data-testid="suggestion"
          >
            <div class="flex flex-col gap-1">
              <p class="break-words font-semibold text-text">{{ s.concept }}</p>
              <p class="num text-text">{{ priceText(s) }}</p>
              <p class="text-sm text-muted">{{ basisText(s) }}</p>
            </div>
            <template v-if="!readonly">
              <div v-if="!s.unit" class="flex max-w-48 flex-col gap-1">
                <label :for="`suggestion-unit-${i}`" class="text-sm font-medium text-text">{{
                  t("catalog.form.unit")
                }}</label>
                <select
                  :id="`suggestion-unit-${i}`"
                  :value="unitOf(s)"
                  class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
                  @change="units[idOf(s)] = ($event.target as HTMLSelectElement).value"
                >
                  <option v-for="u in unitChoices(unitOf(s))" :key="u" :value="u">
                    {{ unitLabel(t, u) }}
                  </option>
                </select>
              </div>
              <div class="flex flex-wrap gap-2">
                <BaseButton
                  write
                  data-action="add"
                  :loading="busy === `add:${idOf(s)}`"
                  :aria-label="t('catalog.suggest.addLabel', { name: s.concept })"
                  @click="add(s)"
                >
                  {{ t("catalog.suggest.add") }}
                </BaseButton>
                <BaseButton
                  write
                  variant="secondary"
                  data-action="dismiss"
                  :loading="busy === `dismiss:${idOf(s)}`"
                  :aria-label="t('catalog.suggest.dismissLabel', { name: s.concept })"
                  @click="dismiss(s)"
                >
                  {{ t("catalog.suggest.dismiss") }}
                </BaseButton>
              </div>
            </template>
          </li>
        </ul>
      </BaseDisclosure>
    </template>
  </div>
</template>
