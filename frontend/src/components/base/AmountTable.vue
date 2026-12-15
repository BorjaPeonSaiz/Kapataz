<script setup lang="ts">
// Tabla de importes de solo lectura (docs/07 §13): tabla real desde 640 px y tarjetas apiladas por
// debajo. Los importes llegan del servidor ya calculados; aquí solo se presentan.
// Un concepto largo sin espacios se parte: en una tabla, break-words no reduce la columna
// (overflow-wrap:anywhere sí), y en una fila flex hace falta min-w-0 (CA-PR-116).
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatMoney, formatQuantity } from "@/lib/format";
import { useMediaQuery } from "@/lib/useMediaQuery";

export type AmountRow = {
  id: string;
  description: string;
  quantity: string;
  unit: string | null;
  unitPrice: string | null;
  discount: string | null;
  amount: string | null;
};

const props = defineProps<{ rows: AmountRow[]; caption: string }>();
defineSlots<{ origin?(props: { row: AmountRow }): unknown }>();
const { t } = useI18n();

const wide = useMediaQuery("(min-width: 640px)");
// La columna «Dto.» solo existe si alguna línea tiene descuento.
const hasDiscount = computed(() => props.rows.some((r) => r.discount && Number(r.discount) > 0));
const price = (r: AmountRow) =>
  r.unitPrice === null ? t("quotes.lines.noPrice") : formatMoney(r.unitPrice);
const qty = (r: AmountRow) => `${formatQuantity(r.quantity)}${r.unit ? ` ${r.unit}` : ""}`;
</script>

<template>
  <table v-if="wide" class="w-full border-collapse text-left text-text" data-testid="amount-table">
    <caption class="sr-only">
      {{
        caption
      }}
    </caption>
    <thead>
      <tr class="border-b-2 border-border-strong text-sm">
        <th scope="col" class="py-2 pr-2 font-semibold">{{ t("quotes.lines.concept") }}</th>
        <th scope="col" class="py-2 pr-2 text-right font-semibold">
          {{ t("quotes.lines.quantity") }}
        </th>
        <th scope="col" class="py-2 pr-2 text-right font-semibold">
          {{ t("quotes.lines.price") }}
        </th>
        <th v-if="hasDiscount" scope="col" class="py-2 pr-2 text-right font-semibold">
          {{ t("quotes.lines.discount") }}
        </th>
        <th scope="col" class="py-2 text-right font-semibold">{{ t("quotes.lines.amount") }}</th>
      </tr>
    </thead>
    <tbody>
      <template v-for="r in rows" :key="r.id">
        <tr>
          <th scope="row" class="py-2 pr-2 text-left font-normal [overflow-wrap:anywhere]">
            {{ r.description }}
          </th>
          <td class="num py-2 pr-2 text-right">{{ qty(r) }}</td>
          <td class="num py-2 pr-2 text-right">{{ price(r) }}</td>
          <td v-if="hasDiscount" class="num py-2 pr-2 text-right">
            {{ r.discount ? `${formatQuantity(r.discount)} %` : "" }}
          </td>
          <td class="num py-2 text-right font-semibold">
            <template v-if="r.amount !== null">{{ formatMoney(r.amount) }}</template>
            <template v-else>
              <span aria-hidden="true">—</span
              ><span class="sr-only">{{ t("quotes.lines.noAmount") }}</span>
            </template>
          </td>
        </tr>
        <tr v-if="$slots.origin" class="border-b border-border">
          <td :colspan="hasDiscount ? 5 : 4" class="pb-2"><slot name="origin" :row="r" /></td>
        </tr>
      </template>
    </tbody>
  </table>

  <ul v-else class="flex flex-col gap-2" :aria-label="caption" data-testid="amount-cards">
    <li
      v-for="r in rows"
      :key="r.id"
      class="flex flex-col gap-1 rounded-md border border-border-strong bg-surface p-3"
    >
      <div class="flex items-start justify-between gap-3">
        <p class="min-w-0 break-words font-semibold text-text">{{ r.description }}</p>
        <p class="num shrink-0 font-semibold text-text">
          <template v-if="r.amount !== null">{{ formatMoney(r.amount) }}</template>
          <template v-else>
            <span aria-hidden="true">—</span
            ><span class="sr-only">{{ t("quotes.lines.noAmount") }}</span>
          </template>
        </p>
      </div>
      <p class="num text-text">
        {{ qty(r) }} × {{ price(r) }}
        <template v-if="r.discount && Number(r.discount) > 0">
          · {{ t("quotes.lines.discount") }} {{ formatQuantity(r.discount) }} %
        </template>
      </p>
      <slot name="origin" :row="r" />
    </li>
  </ul>
</template>
