<script setup lang="ts">
// Una línea del editor (docs/07 §5.4): tarjeta apilada con concepto, cantidad × precio, importe
// del servidor y origen del precio. «Editar» despliega los campos dentro de la misma tarjeta.
import { computed, useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import type { CatalogItem } from "@/features/catalog/api";
import { formatMoney, formatQuantity } from "@/lib/format";
import { isBlank, MONEY, parseDecimal, QUANTITY } from "@/lib/decimal";
import type { LineField, LineForm } from "./draftForm";
import PriceOrigin from "./PriceOrigin.vue";
import { unitChoices, unitLabel } from "./units";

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

const uid = useId();
const titleId = `line-${uid}-title`;
const originId = `line-${uid}-origin`;

const title = computed(() => line.value.description.trim() || t("quotes.lines.untitled"));
const unpriced = computed(() => isBlank(line.value.unitPrice));
const source = computed(() =>
  line.value.priceSource.kind === "none"
    ? { ...line.value.priceSource, sample_count: props.samples ?? null }
    : line.value.priceSource,
);
const hasAmount = computed(() => line.value.amount !== null);
// Lo que escribió la persona (no es un importe calculado): «3 ud × 45,00 €».
const detail = computed(() => {
  const q = formatQuantity(parseDecimal(line.value.quantity, QUANTITY) ?? line.value.quantity);
  const unit = line.value.unit ? ` ${line.value.unit}` : "";
  const price = unpriced.value
    ? t("quotes.lines.noPrice")
    : formatMoney(parseDecimal(line.value.unitPrice, MONEY) ?? "");
  return `${q}${unit} × ${price}`;
});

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

// El nombre accesible de la línea incluye el origen del precio (CA-PR-29).
const accessibleName = computed(() =>
  t("quotes.lines.line", { n: props.index + 1, concept: title.value }),
);

const units = computed(() => unitChoices(line.value.unit));
const unitText = (value: string) => unitLabel(t, value);
</script>

<template>
  <li
    class="flex flex-col gap-2 rounded-md border border-border-strong bg-surface p-3"
    :data-line-key="line.key"
    :data-line-id="line.id ?? undefined"
    :aria-labelledby="`${titleId} ${originId}`"
    data-testid="quote-line"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="flex min-w-0 flex-col gap-1">
        <h3 :id="titleId" class="break-words font-sans text-base font-semibold text-text">
          {{ title }}
        </h3>
        <p class="num text-text">{{ detail }}</p>
      </div>
      <p
        class="num shrink-0 text-lg font-semibold text-text"
        :class="stale ? 'opacity-60' : ''"
        data-testid="line-amount"
      >
        <template v-if="hasAmount">{{ formatMoney(line.amount) }}</template>
        <template v-else>
          <span aria-hidden="true">—</span>
          <span class="sr-only">{{ t("quotes.lines.noAmount") }}</span>
        </template>
      </p>
    </div>

    <PriceOrigin :id="originId" :source="source" :replaced="line.replaced" />

    <div class="flex flex-wrap gap-2">
      <BaseButton
        variant="secondary"
        :aria-expanded="open"
        :aria-label="`${open ? t('quotes.lines.done') : t('quotes.lines.edit')}: ${accessibleName}`"
        @click="emit('toggle')"
      >
        {{ open ? t("quotes.lines.done") : t("quotes.lines.edit") }}
      </BaseButton>
      <BaseButton
        v-if="unpriced && !readonly"
        variant="ghost"
        :aria-label="`${t('quotes.lines.setPrice')}: ${title}`"
        @click="emit('setPrice')"
      >
        {{ t("quotes.lines.setPrice") }}
      </BaseButton>
    </div>

    <div v-if="open" class="mt-1 flex flex-col gap-3" data-testid="line-fields">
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

      <div class="grid grid-cols-2 gap-3">
        <BaseField
          v-model="line.quantity"
          data-field="quantity"
          :label="t('quotes.lines.quantity')"
          inputmode="decimal"
          autocomplete="off"
          :error="errors.quantity"
          :readonly="readonly"
          @focusout="
            emit('touch', 'quantity');
            emit('commit');
          "
        />
        <div class="flex flex-col gap-1" data-field="unit">
          <label :for="`${titleId}-unit`" class="text-sm font-medium text-text">
            {{ t("quotes.lines.unit") }}
          </label>
          <select
            :id="`${titleId}-unit`"
            v-model="line.unit"
            :disabled="readonly"
            class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
            @change="
              emit('propose');
              emit('commit');
            "
          >
            <option v-for="u in units" :key="u" :value="u">{{ unitText(u) }}</option>
          </select>
        </div>
        <BaseField
          v-model="line.unitPrice"
          data-field="unitPrice"
          :label="t('quotes.lines.price')"
          inputmode="decimal"
          autocomplete="off"
          :error="errors.unitPrice"
          :readonly="readonly"
          @focusout="
            emit('touch', 'unitPrice');
            emit('commit');
          "
        />
        <BaseField
          v-model="line.discount"
          data-field="discount"
          :label="`${t('quotes.lines.discount')} (%)`"
          inputmode="decimal"
          autocomplete="off"
          :error="errors.discount"
          :readonly="readonly"
          @focusout="
            emit('touch', 'discount');
            emit('commit');
          "
        />
      </div>

      <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
        <input
          v-model="line.isMaterial"
          type="checkbox"
          class="focus-ring h-5 w-5 shrink-0"
          :disabled="readonly"
          @change="emit('commit')"
        />
        {{ t("quotes.lines.material") }}
      </label>

      <BaseDisclosure :label="t('quotes.lines.moreOptions')">
        <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
          <input
            v-model="line.outsideWorks"
            type="checkbox"
            class="focus-ring h-5 w-5 shrink-0"
            :disabled="readonly"
            :aria-describedby="`${titleId}-outside`"
            @change="emit('commit')"
          />
          {{ t("quotes.lines.outside") }}
        </label>
        <p :id="`${titleId}-outside`" class="text-sm text-muted">
          {{ t("quotes.lines.outsideHelp") }}
        </p>
      </BaseDisclosure>

      <div v-if="!readonly" class="flex flex-wrap gap-2">
        <BaseButton variant="secondary" :disabled="index === 0" @click="emit('move', -1)">
          {{ t("quotes.lines.up") }}
        </BaseButton>
        <BaseButton variant="secondary" :disabled="index === count - 1" @click="emit('move', 1)">
          {{ t("quotes.lines.down") }}
        </BaseButton>
        <BaseButton v-if="canSaveCatalog" variant="secondary" @click="emit('saveCatalog')">
          {{ t("quotes.lines.saveCatalog") }}
        </BaseButton>
        <BaseButton variant="secondary" @click="emit('remove')">
          {{ t("quotes.lines.remove") }}
        </BaseButton>
      </div>
    </div>
  </li>
</template>
