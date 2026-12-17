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
const rows = computed(() => {
  const totals = s.value.totals;
  const out: { key: string; label: string; value: string; minus?: boolean }[] = [
    { key: "customer", label: t("invoices.issue.customer"), value: s.value.customer_name },
  ];
  if (s.value.description) {
    out.push({
      key: "description",
      label: t("invoices.issue.description"),
      value: s.value.description,
    });
  }
  out.push({ key: "base", label: t("invoices.issue.base"), value: money(totals.base) });
  out.push({ key: "vat", label: t("invoices.issue.vat"), value: money(totals.tax) });
  if (Number(totals.withholding) > 0) {
    out.push({
      key: "withholding",
      label: t("invoices.issue.withholding"),
      value: money(totals.withholding),
      minus: true,
    });
  }
  if (Number(totals.guarantee) > 0) {
    out.push({
      key: "guarantee",
      label: t("invoices.issue.guarantee"),
      value: money(totals.guarantee),
      minus: true,
    });
  }
  out.push({ key: "total", label: t("invoices.issue.total"), value: money(totals.total) });
  if (Number(totals.withholding) > 0 || Number(totals.guarantee) > 0) {
    out.push({ key: "due", label: t("invoices.issue.due"), value: money(totals.amount_due) });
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
          <template v-if="row.minus">
            <span class="sr-only">{{ t("common.minus") }} </span><span aria-hidden="true">−</span>
          </template>
          {{ row.value }}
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
