<script setup lang="ts">
// Hoja «Emitir factura» (docs/08 §9, docs/02 §Diseño «Confirmación de emisión»). Cabecera en
// tinta y botón fiscal que repite el número; foco inicial en «Volver» y no se confirma con Intro
// desde un campo (ConfirmSheet, CA-FA-21). Con exceso sobre lo pendiente hay que marcar la
// casilla (CA-FA-22). Si el número cambia con la hoja abierta, el aviso recibe el foco (CA-FA-23).
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatDate, formatMoney } from "@/lib/format";
import type { IssueSummary } from "./api";
import SignedAmount from "./SignedAmount.vue";

const props = defineProps<{
  summary: IssueSummary;
  changed: "number" | "data" | null;
  error: string;
  loading: boolean;
}>();
const accepted = defineModel<boolean>("accepted", { default: false });
const emit = defineEmits<{ confirm: []; cancel: [] }>();
const { t } = useI18n();
const notice = ref<HTMLElement | null>(null);

const s = computed(() => props.summary);
const money = (v: string | null) => formatMoney(v);
// Un importe va con su signo (SignedAmount); `subtract`, si se resta del total (R8-F-04).
type Row = { key: string; label: string } & (
  { value: string } | { amount: string | null; subtract?: boolean }
);
const rows = computed(() => {
  const totals = s.value.totals;
  // En una rectificativa por diferencias son negativas: también salen, y se suman.
  const withheld = Number(totals.withholding) !== 0;
  const guaranteed = Number(totals.guarantee) !== 0;
  const out: Row[] = [
    { key: "customer", label: t("invoices.issue.customer"), value: s.value.customer_name },
  ];
  if (s.value.description) {
    out.push({
      key: "description",
      label: t("invoices.issue.description"),
      value: s.value.description,
    });
  }
  out.push({ key: "base", label: t("invoices.issue.base"), amount: totals.base });
  out.push({ key: "vat", label: t("invoices.issue.vat"), amount: totals.tax });
  if (withheld) {
    out.push({
      key: "withholding",
      label: t("invoices.issue.withholding"),
      amount: totals.withholding,
      subtract: true,
    });
  }
  if (guaranteed) {
    out.push({
      key: "guarantee",
      label: t("invoices.issue.guarantee"),
      amount: totals.guarantee,
      subtract: true,
    });
  }
  out.push({ key: "total", label: t("invoices.issue.total"), amount: totals.total });
  if (withheld || guaranteed) {
    out.push({ key: "due", label: t("invoices.issue.due"), amount: totals.amount_due });
  }
  out.push({ key: "date", label: t("invoices.issue.date"), value: formatDate(s.value.issue_date) });
  out.push({
    key: "dueDate",
    label: t("invoices.issue.dueDate"),
    value: s.value.due_date ? formatDate(s.value.due_date) : t("invoices.issue.noDueDate"),
  });
  return out;
});
// En una rectificativa, qué pasará con el dinero al emitirla (docs/08 §10.2).
const afterText = computed(() => {
  const after = s.value.balance_after;
  if (!after) return "";
  if (after.status === "refund_due") {
    return t("invoices.issue.afterRefund", { amount: money(after.refundable) });
  }
  if (after.status === "pending" || after.status === "partially_paid") {
    return t("invoices.issue.afterPending", { amount: money(after.pending) });
  }
  return t("invoices.issue.afterNothing");
});
// El número no se parte por el guion en un móvil estrecho (R8-F-07): en un bloque baja entero a la
// línea siguiente, y solo se parte si ni solo cabe (una serie de 10 caracteres a 320 px).
const labelParts = computed(() => {
  const label = confirmLabel.value;
  const number = s.value.number;
  const at = props.loading || !number ? -1 : label.indexOf(number);
  return at < 0 ? null : ([label.slice(0, at), number, label.slice(at + number.length)] as const);
});
const needsExcess = computed(() => s.value.pending_excess !== null);
const blocked = computed(() => needsExcess.value && !accepted.value);
const confirmLabel = computed(() =>
  props.loading
    ? t("invoices.issue.working")
    : t("invoices.issue.confirm", { number: s.value.number }),
);

watch(
  () => [props.changed, props.summary] as const,
  async ([changed]) => {
    if (!changed) return;
    await nextTick();
    notice.value?.focus();
  },
);
</script>

<template>
  <ConfirmSheet
    fiscal
    :title="t('invoices.issue.title')"
    :body="t('invoices.issue.intro')"
    :confirm-label="confirmLabel"
    :cancel-label="t('invoices.issue.cancel')"
    :loading="loading"
    :confirm-disabled="blocked"
    :disabled-reason="t('invoices.issue.excessReason')"
    @confirm="emit('confirm')"
    @cancel="emit('cancel')"
  >
    <!-- Un solo hijo: el botón separa sus hijos con un hueco. -->
    <template v-if="labelParts" #confirm>
      <span
        >{{ labelParts[0]
        }}<span class="inline-block" data-testid="issue-number">{{ labelParts[1] }}</span
        >{{ labelParts[2] }}</span
      >
    </template>
    <div
      v-if="changed"
      ref="notice"
      role="alert"
      tabindex="-1"
      class="mb-3 rounded-md border-l-4 border-warning bg-warning-bg p-3 font-semibold text-text outline-none focus-visible:outline-2"
      data-testid="issue-changed"
    >
      {{
        changed === "number"
          ? t("invoices.issue.changed", { number: summary.number })
          : t("invoices.issue.changedData")
      }}
    </div>
    <BaseAlert v-if="error" tone="danger" :title="error" class="mb-3" />
    <!-- minmax(0,1fr): un cliente largo sin espacios no saca el total de la hoja. -->
    <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1" data-testid="issue-summary">
      <template v-for="row in rows" :key="row.key">
        <dt class="text-muted">{{ row.label }}</dt>
        <dd class="num break-words text-right font-semibold" :data-row="row.key">
          <SignedAmount v-if="'amount' in row" :value="row.amount" :subtract="row.subtract" />
          <template v-else>{{ row.value }}</template>
        </dd>
      </template>
    </dl>
    <p v-if="afterText" class="mt-3 font-semibold text-text" data-testid="issue-after">
      {{ afterText }}
    </p>
    <p v-if="summary.demo" class="mt-3 text-sm text-text">{{ t("invoices.issue.demo") }}</p>
    <label
      v-if="needsExcess && summary.pending_excess"
      class="mt-3 flex min-h-11 cursor-pointer items-start gap-3 text-text"
    >
      <input
        v-model="accepted"
        type="checkbox"
        class="focus-ring mt-1 h-5 w-5 shrink-0"
        data-testid="accept-excess"
      />
      {{ t("invoices.issue.excess", { amount: formatMoney(summary.pending_excess.excess) }) }}
    </label>
  </ConfirmSheet>
</template>
