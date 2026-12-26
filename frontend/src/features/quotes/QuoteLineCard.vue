<script setup lang="ts">
// Una línea del presupuesto (docs/07 §5.4): la tarjeta común con el concepto buscado en el
// catálogo, el origen del precio y «Poner precio».
import { computed, useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import LineCard from "@/components/editor/LineCard.vue";
import type { LineField } from "@/components/editor/lineForm";
import type { CatalogItem } from "@/features/catalog/api";
import { formatMoney } from "@/lib/format";
import { isBlank } from "@/lib/decimal";
import type { LineForm } from "./draftForm";
import PriceOrigin from "./PriceOrigin.vue";

const MAX_SUGGESTIONS = 8;
const props = defineProps<{
  /** La línea del formulario: se edita en su sitio, como el resto del borrador. */
  data: LineForm;
  index: number;
  count: number;
  open: boolean;
  readonly: boolean;
  errors: Partial<Record<LineField, string>>;
  catalog: CatalogItem[];
  canSaveCatalog: boolean;
  /** Los importes no son los de lo escrito: se atenúan. */
  stale: boolean;
  /** Muestras del histórico de una línea sin precio; `undefined` si aún no se sabe. */
  samples?: number;
}>();
const emit = defineEmits<{
  toggle: [];
  remove: [];
  move: [delta: -1 | 1];
  commit: [];
  touch: [field: LineField];
  pick: [item: CatalogItem];
  saveCatalog: [];
  setPrice: [];
  /** Concepto o unidad terminados: se puede pedir el precio al servidor. */
  propose: [];
}>();
const line = computed(() => props.data);
const { t } = useI18n();

const originId = `line-${useId()}-origin`;
const unpriced = computed(() => isBlank(line.value.unitPrice));
const source = computed(() =>
  line.value.priceSource.kind === "none"
    ? { ...line.value.priceSource, sample_count: props.samples ?? null }
    : line.value.priceSource,
);

const norm = (s: string) =>
  s
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase();
const matches = computed(() => {
  const text = norm(line.value.description.trim());
  const found = props.catalog.filter((c) => !text || norm(c.concept).includes(text));
  return found.slice(0, MAX_SUGGESTIONS);
});
const options = computed<ComboOption[]>(() =>
  matches.value.map((c) => ({
    id: c.id,
    label: t("quotes.lines.suggestionItem", {
      concept: c.concept,
      price: formatMoney(c.reference_price),
      unit: c.unit,
    }),
  })),
);
const resultsLabel = computed(() =>
  t("quotes.lines.suggestions", { count: options.value.length }, options.value.length),
);
function onPick(option: ComboOption) {
  const item = props.catalog.find((c) => c.id === option.id);
  if (item) emit("pick", item);
}
</script>

<template>
  <!-- El nombre accesible de la línea incluye el origen del precio (CA-PR-29). -->
  <LineCard
    :data="data"
    :index="index"
    :count="count"
    :open="open"
    :readonly="readonly"
    :errors="errors"
    :stale="stale"
    :described-by="originId"
    :data-line-id="line.id ?? undefined"
    data-testid="quote-line"
    @toggle="emit('toggle')"
    @remove="emit('remove')"
    @move="(delta) => emit('move', delta)"
    @commit="emit('commit')"
    @touch="(field) => emit('touch', field)"
    @unit="emit('propose')"
  >
    <template #origin>
      <PriceOrigin :id="originId" :source="source" :replaced="line.replaced" />
    </template>
    <template #actions="{ title }">
      <BaseButton
        v-if="unpriced && !readonly"
        variant="ghost"
        :aria-label="`${t('quotes.lines.setPrice')}: ${title}`"
        @click="emit('setPrice')"
      >
        {{ t("quotes.lines.setPrice") }}
      </BaseButton>
    </template>
    <template #concept>
      <ComboBox
        v-model="line.description"
        data-field="description"
        :label="t('quotes.lines.concept')"
        :options="readonly ? [] : options"
        :results-label="resultsLabel"
        :error="errors.description"
        :readonly="readonly"
        :maxlength="200"
        @select="onPick"
        @blur="
          emit('touch', 'description');
          emit('propose');
          emit('commit');
        "
      />
    </template>
    <template #tools>
      <BaseButton v-if="canSaveCatalog" variant="secondary" @click="emit('saveCatalog')">
        {{ t("quotes.lines.saveCatalog") }}
      </BaseButton>
    </template>
  </LineCard>
</template>
