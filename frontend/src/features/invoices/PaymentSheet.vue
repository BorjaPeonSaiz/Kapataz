<script setup lang="ts">
// Hoja «Apuntar cobro» o «Apuntar devolución» (docs/08 §10.1, D6, CA-FA-34 a 36). El importe
// viene de lo que toca cobrar ahora o de lo que hay que devolver, la fecha es hoy y la forma de
// pago no viene marcada. En una obra al 10 %, efectivo y Bizum avisan sin impedir guardar
// (RN-F-13). Los topes los pone el servidor: si se pasa, se dice cuánto queda y el foco vuelve
// al importe.
import { computed, nextTick, reactive, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { MONEY, decimalProblem, parseDecimal, toInput } from "@/lib/decimal";
import { formatMoney } from "@/lib/format";
import { spainToday } from "@/lib/spainDate";
import { useQuotesStore } from "@/stores/quotes";
import { getInvoice, registerMovement, type Invoice, type PaymentMethod } from "./api";

const METHODS: PaymentMethod[] = ["transfer", "card", "cash", "bizum", "cheque", "deposit"];

const props = defineProps<{ invoice: Invoice; kind: "payment" | "refund" }>();
const emit = defineEmits<{ saved: [invoice: Invoice, message: string]; cancel: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();
const uid = useId();

const settlement = computed(() => props.invoice.settlement);
const balance = computed(() => settlement.value?.balance ?? null);
const refund = computed(() => props.kind === "refund");
const today = spainToday();

const form = reactive({
  amount: toInput(refund.value ? balance.value?.refundable : balance.value?.due_now, 2),
  date: today,
  method: "" as PaymentMethod | "",
});
const errors = reactive({ amount: "", date: "", method: "" });
const failure = ref("");
const saving = ref(false);
/** Se ha enviado y no se sabe si se apuntó: hasta saberlo no se repite, o se cobraría dos veces. */
const unsure = ref(false);
const root = ref<HTMLElement | null>(null);

const intro = computed(() => {
  const b = balance.value;
  if (!b) return "";
  if (refund.value) return t("invoices.payment.refund", { amount: formatMoney(b.refundable) });
  if (b.due_now !== b.pending) {
    return t("invoices.payment.dueNow", { amount: formatMoney(b.due_now) });
  }
  return t("invoices.payment.pending", { amount: formatMoney(b.pending) });
});
const confirmLabel = computed(() => {
  if (unsure.value) return t("invoices.payment.check");
  return refund.value ? t("invoices.payment.saveRefund") : t("invoices.payment.save");
});
const warning = computed(() =>
  !refund.value && form.method && settlement.value?.warn_methods.includes(form.method)
    ? t(`invoices.payment.warn.${form.method}`)
    : "",
);

async function focusAmount() {
  await nextTick();
  root.value?.querySelector<HTMLInputElement>('[data-field="amount"] input')?.focus();
}

function validate(): string | null {
  errors.amount = "";
  errors.date = "";
  errors.method = "";
  const amount = parseDecimal(form.amount, MONEY);
  // Cero no vale: «0», «0,00» o «000».
  if (
    decimalProblem(form.amount, MONEY) !== null ||
    amount === null ||
    /^0*(\.0*)?$/.test(amount)
  ) {
    errors.amount = t("invoices.payment.amountError");
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.date)) errors.date = t("invoices.payment.dateError");
  else if (form.date > today) errors.date = t("invoices.payment.futureDate");
  if (!form.method) errors.method = t("invoices.payment.methodError");
  return errors.amount || errors.date || errors.method ? null : amount;
}

/** ¿Se apuntó? Se busca en la factura un movimiento igual que antes no estaba. */
async function check(amount: string) {
  saving.value = true;
  const r = quotes.observe(await getInvoice(props.invoice.id));
  saving.value = false;
  unsure.value = !r.ok;
  if (!r.ok) {
    failure.value = t("invoices.payment.unsure");
    return;
  }
  const known = new Set(settlement.value?.movements.map((m) => m.id));
  const found = r.data.settlement?.movements.some(
    (m) =>
      !known.has(m.id) &&
      m.invoice.id === props.invoice.id &&
      m.kind === props.kind &&
      m.paid_at === form.date &&
      formatMoney(m.amount) === formatMoney(amount),
  );
  if (found) emit("saved", r.data, doneMessage(r.data));
  else failure.value = t("invoices.payment.notSaved");
}

async function save() {
  if (saving.value) return;
  failure.value = "";
  const amount = validate();
  if (amount === null || !form.method) {
    const first = errors.amount ? "amount" : errors.date ? "date" : "method";
    await nextTick();
    root.value?.querySelector<HTMLElement>(`[data-field="${first}"] input`)?.focus();
    return;
  }
  if (unsure.value) return check(amount);
  saving.value = true;
  const r = await registerMovement(props.invoice.id, {
    kind: props.kind,
    amount,
    paid_at: form.date,
    method: form.method,
  });
  quotes.observe(r);
  saving.value = false;
  if (r.ok) {
    emit("saved", r.data, doneMessage(r.data));
    return;
  }
  if (r.type === PROBLEM.paymentExceedsPending && r.pending !== undefined) {
    errors.amount = t("invoices.payment.tooMuch", { amount: formatMoney(r.pending) });
    await focusAmount();
  } else if (r.type === PROBLEM.refundExceedsOverpaid && r.refundable !== undefined) {
    errors.amount = t("invoices.payment.tooMuchRefund", { amount: formatMoney(r.refundable) });
    await focusAmount();
  } else if (r.type === PROBLEM.paymentInvalid) {
    errors.date = form.date > today ? t("invoices.payment.futureDate") : "";
    if (!errors.date) errors.amount = t("invoices.payment.amountError");
    await focusAmount();
  } else if (r.type === PROBLEM.invoiceSubstituted) {
    failure.value = t("invoices.payment.substituted");
  } else if (r.offline || (r.status >= 500 && !r.type)) {
    // Ha podido llegar y perderse solo la respuesta (S10-47).
    await check(amount);
  } else {
    failure.value = t(problemMessageKey(r));
  }
}

function doneMessage(updated: Invoice): string {
  if (refund.value) return t("invoices.payment.doneRefund");
  const after = updated.settlement?.balance;
  if (after && (after.status === "pending" || after.status === "partially_paid")) {
    return t("invoices.payment.done", { amount: formatMoney(after.pending) });
  }
  return t("invoices.payment.donePaid");
}
</script>

<template>
  <ConfirmSheet
    write
    :title="refund ? t('invoices.payment.titleRefund') : t('invoices.payment.title')"
    :confirm-label="confirmLabel"
    :cancel-label="t('invoices.payment.cancel')"
    :loading="saving"
    @confirm="save"
    @cancel="emit('cancel')"
  >
    <div ref="root" class="flex flex-col gap-3">
      <p class="num font-semibold text-text" data-testid="payment-intro">{{ intro }}</p>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
      <BaseField
        v-model="form.amount"
        :disabled="unsure"
        data-field="amount"
        :label="t('invoices.payment.amount')"
        inputmode="decimal"
        autocomplete="off"
        :error="errors.amount"
      />
      <BaseField
        v-model="form.date"
        :disabled="unsure"
        data-field="date"
        type="date"
        :label="t('invoices.payment.date')"
        autocomplete="off"
        :error="errors.date"
      />
      <fieldset
        class="flex flex-col gap-1"
        data-field="method"
        :disabled="unsure"
        :aria-describedby="errors.method ? `${uid}-method-error` : undefined"
      >
        <legend class="text-sm font-medium text-text">
          {{ refund ? t("invoices.payment.methodRefund") : t("invoices.payment.method") }}
        </legend>
        <label
          v-for="m in METHODS"
          :key="m"
          class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
        >
          <input
            v-model="form.method"
            type="radio"
            :name="`${uid}-method`"
            :value="m"
            class="focus-ring h-5 w-5 shrink-0"
          />
          {{ t(`invoices.detail.method.${m}`) }}
        </label>
        <p v-if="errors.method" :id="`${uid}-method-error`" class="text-sm text-danger">
          {{ errors.method }}
        </p>
      </fieldset>
      <BaseAlert v-if="warning" tone="warning" :title="warning" data-testid="method-warning" />
    </div>
  </ConfirmSheet>
</template>
