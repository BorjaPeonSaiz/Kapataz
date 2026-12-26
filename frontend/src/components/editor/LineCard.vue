<script setup lang="ts">
// Una línea de un borrador (docs/07 §5.4, docs/08 §8.2): tarjeta apilada con concepto, cantidad ×
// precio e importe del servidor. «Editar» despliega los campos dentro de la misma tarjeta. Lo que
// solo tiene un documento (catálogo y origen del precio, trabajo adicional) entra por las ranuras.
import { computed, useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import { formatMoney, formatQuantity } from "@/lib/format";
import { isBlank, MONEY, parseDecimal, QUANTITY } from "@/lib/decimal";
import { unitChoices, unitLabel } from "@/lib/units";
import type { LineField, LineFields } from "./lineForm";

const props = defineProps<{
  /** La línea del formulario: se edita en su sitio, como el resto del borrador. */
  data: LineFields;
  index: number;
  count: number;
  open: boolean;
  readonly: boolean;
  errors: Partial<Record<LineField, string>>;
  /** Los importes no son los de lo escrito: se atenúan. */
  stale: boolean;
  /** Id de lo que completa el nombre accesible de la línea (el origen del precio, CA-PR-29). */
  describedBy?: string;
  /** Solo se cambia el texto; dice por qué el resto no. */
  textOnly?: string;
}>();
const emit = defineEmits<{
  toggle: [];
  remove: [];
  move: [delta: -1 | 1];
  commit: [];
  touch: [field: LineField];
  /** Se ha elegido otra unidad (antes de guardar). */
  unit: [];
}>();
defineSlots<{
  /** Bajo la cantidad y el precio, en la cabecera. */
  note?(): unknown;
  /** Entre la cabecera y los botones. */
  origin?(): unknown;
  /** Junto a «Editar». */
  actions?(props: { title: string }): unknown;
  /** En lugar del campo del concepto. */
  concept?(): unknown;
  /** Entre «Bajar» y «Quitar». */
  tools?(): unknown;
}>();
const line = computed(() => props.data);
const { t } = useI18n();

const titleId = `line-${useId()}-title`;
const title = computed(() => line.value.description.trim() || t("quotes.lines.untitled"));
// Lo que escribió la persona (no es un importe calculado): «3 ud × 45,00 €».
const detail = computed(() => {
  const q = formatQuantity(parseDecimal(line.value.quantity, QUANTITY) ?? line.value.quantity);
  const unit = line.value.unit ? ` ${line.value.unit}` : "";
  const price = isBlank(line.value.unitPrice)
    ? t("quotes.lines.noPrice")
    : formatMoney(parseDecimal(line.value.unitPrice, MONEY) ?? "");
  return `${q}${unit} × ${price}`;
});
const accessibleName = computed(() =>
  t("quotes.lines.line", { n: props.index + 1, concept: title.value }),
);
const units = computed(() => unitChoices(line.value.unit));
const unitText = (value: string) => unitLabel(t, value);

function leave(field: LineField) {
  emit("touch", field);
  emit("commit");
}
</script>

<template>
  <li
    class="flex flex-col gap-2 rounded-md border border-border-strong bg-surface p-3"
    :data-line-key="line.key"
    :aria-labelledby="describedBy ? `${titleId} ${describedBy}` : titleId"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="flex min-w-0 flex-col gap-1">
        <h3 :id="titleId" class="break-words font-sans text-base font-semibold text-text">
          {{ title }}
        </h3>
        <p class="num text-text">{{ detail }}</p>
        <slot name="note" />
      </div>
      <p
        class="num shrink-0 text-lg font-semibold text-text"
        :class="stale ? 'opacity-60' : ''"
        data-testid="line-amount"
      >
        <template v-if="line.amount !== null">{{ formatMoney(line.amount) }}</template>
        <template v-else>
          <span aria-hidden="true">—</span>
          <span class="sr-only">{{ t("quotes.lines.noAmount") }}</span>
        </template>
      </p>
    </div>

    <slot name="origin" />

    <div class="flex flex-wrap gap-2">
      <BaseButton
        variant="secondary"
        :aria-expanded="open"
        :aria-label="`${open ? t('quotes.lines.done') : t('quotes.lines.edit')}: ${accessibleName}`"
        @click="emit('toggle')"
      >
        {{ open ? t("quotes.lines.done") : t("quotes.lines.edit") }}
      </BaseButton>
      <slot name="actions" :title="title" />
    </div>

    <div v-if="open" class="mt-1 flex flex-col gap-3" data-testid="line-fields">
      <slot name="concept">
        <BaseField
          v-model="line.description"
          data-field="description"
          :label="t('quotes.lines.concept')"
          autocomplete="off"
          :maxlength="200"
          :error="errors.description"
          :readonly="readonly"
          @focusout="leave('description')"
        />
      </slot>
      <p v-if="textOnly" class="text-sm text-muted">{{ textOnly }}</p>
      <template v-else>
        <div class="grid grid-cols-2 gap-3">
          <BaseField
            v-model="line.quantity"
            data-field="quantity"
            :label="t('quotes.lines.quantity')"
            inputmode="decimal"
            autocomplete="off"
            :error="errors.quantity"
            :readonly="readonly"
            @focusout="leave('quantity')"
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
                emit('unit');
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
            @focusout="leave('unitPrice')"
          />
          <BaseField
            v-model="line.discount"
            data-field="discount"
            :label="`${t('quotes.lines.discount')} (%)`"
            inputmode="decimal"
            autocomplete="off"
            :error="errors.discount"
            :readonly="readonly"
            @focusout="leave('discount')"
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
          <slot name="tools" />
          <BaseButton variant="secondary" @click="emit('remove')">
            {{ t("quotes.lines.remove") }}
          </BaseButton>
        </div>
      </template>
    </div>
  </li>
</template>
