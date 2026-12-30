<script setup lang="ts">
// Cobros y devoluciones de la factura y de las que comparten su saldo (docs/08 §10.1, ADR-037).
// Un movimiento anulado sigue en la lista, atenuado y con «Anulado el…» en texto, y no suma
// (CA-FA-37): el importe no se tacha como única señal. Anular pide confirmación y no tiene vuelta
// atrás; si te equivocaste, se apunta el bueno.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatDate, formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { voidMovement, type Invoice, type Movement } from "./api";

const props = defineProps<{ invoice: Invoice; canVoid: boolean }>();
const emit = defineEmits<{ updated: [invoice: Invoice, message: string] }>();
const { t } = useI18n();
const quotes = useQuotesStore();

const movements = computed(() => props.invoice.settlement?.movements ?? []);
const target = ref<Movement | null>(null);
const voiding = ref(false);
const failure = ref("");

function ask(m: Movement) {
  failure.value = "";
  target.value = m;
}

async function confirmVoid() {
  const m = target.value;
  if (!m || voiding.value) return;
  voiding.value = true;
  const r = quotes.observe(await voidMovement(props.invoice.id, m.id));
  voiding.value = false;
  target.value = null;
  if (r.ok) {
    emit("updated", r.data, t("invoices.void.done"));
    return;
  }
  failure.value =
    r.type === PROBLEM.voidNotAllowed
      ? t("invoices.void.notAllowed")
      : r.type === PROBLEM.paymentAlreadyVoided
        ? t("invoices.void.already")
        : r.offline
          ? t("errors.network")
          : t(problemMessageKey(r));
}
</script>

<template>
  <section class="flex flex-col gap-2" aria-labelledby="payments">
    <h2 id="payments" class="font-display text-xl text-text">
      {{ t("invoices.detail.payments") }}
    </h2>
    <BaseAlert v-if="failure" tone="danger" :title="failure" />
    <p v-if="!movements.length" class="text-muted">
      {{ t("invoices.detail.noPayments") }}
    </p>
    <ul v-else class="flex flex-col gap-1">
      <li
        v-for="m in movements"
        :key="m.id"
        class="flex flex-wrap items-center justify-between gap-2"
        :class="m.voided_at ? 'text-muted' : 'text-text'"
        data-testid="movement"
      >
        <span class="num">
          {{ formatDate(m.paid_at) }} ·
          {{
            m.kind === "refund"
              ? t("invoices.detail.refund")
              : t(`invoices.detail.method.${m.method}`)
          }}
          <template v-if="m.invoice.id !== invoice.id">
            · {{ t("invoices.detail.movementIn", { number: m.invoice.number }) }}
          </template>
          <template v-if="m.voided_at">
            · {{ t("invoices.detail.voided", { date: formatDate(m.voided_at) }) }}
          </template>
        </span>
        <span class="flex items-center gap-2">
          <span class="num font-semibold">{{ formatMoney(m.amount) }}</span>
          <BaseButton v-if="canVoid && !m.voided_at" variant="ghost" @click="ask(m)">
            {{ t("invoices.void.action") }}
            <span class="sr-only">
              {{
                t("invoices.void.actionSr", {
                  amount: formatMoney(m.amount),
                  date: formatDate(m.paid_at),
                })
              }}
            </span>
          </BaseButton>
        </span>
      </li>
    </ul>
    <ConfirmSheet
      v-if="target"
      write
      :title="target.kind === 'refund' ? t('invoices.void.titleRefund') : t('invoices.void.title')"
      :body="t('invoices.void.body')"
      :confirm-label="t('invoices.void.confirm')"
      :cancel-label="t('invoices.void.cancel')"
      :loading="voiding"
      danger
      @confirm="confirmVoid"
      @cancel="target = null"
    />
  </section>
</template>
