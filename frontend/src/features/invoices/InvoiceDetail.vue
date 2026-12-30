<script setup lang="ts">
// Ficha de una factura emitida (docs/08 §10). Nada es editable: no hay «Editar» deshabilitado.
// Candado con texto accesible, borde continuo y fondo `issued-bg` (CA-FA-14). El saldo lo da el
// servidor y es el mismo en la factura y sus rectificativas (ADR-037). La acción principal sale
// del saldo: apuntar un cobro, apuntar una devolución o, sin nada pendiente, compartir el PDF
// (CA-FA-33). Una sustituida no se cobra: su saldo está en la nueva. En solo lectura (RN-12) se
// ve todo, pero no se cobra, no se anula y no se corrige. «Corregir la factura» va en «Más» y lleva
// a su pantalla (§10.2). Un borrador de rectificativa solo se ve aquí en solo lectura.
import { computed, nextTick, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MoreMenu, { type MenuItem } from "@/components/base/MoreMenu.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import { formatDate, formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import type { Invoice } from "./api";
import InvoiceChips from "./InvoiceChips.vue";
import InvoiceHistory from "./InvoiceHistory.vue";
import InvoiceMovements from "./InvoiceMovements.vue";
import InvoiceTotals from "./InvoiceTotals.vue";
import PaymentSheet from "./PaymentSheet.vue";
import ReminderSheet from "./ReminderSheet.vue";

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ updated: [invoice: Invoice] }>();
const { t } = useI18n();
const store = useQuotesStore();
const route = useRoute();
const router = useRouter();
const title = ref<HTMLElement | null>(null);

const inv = computed(() => props.invoice);
const issued = computed(() => inv.value.status === "issued");
const settlement = computed(() => inv.value.settlement);
const balance = computed(() => settlement.value?.balance ?? null);
// El aviso de recién emitida sale una vez: se quita de la dirección al abrir la ficha, para que no
// vuelva al recargar ni al volver atrás (R8-F-15).
const justIssued = ref(issued.value && route.query.emitida === "1");
// Tiene rectificativas por diferencias: «Rectificada» (docs/08 §3.3).
const rectified = computed(
  () =>
    inv.value.kind === "invoice" &&
    (settlement.value?.shared_with ?? []).some(
      (r) => r.kind === "corrective" && r.correction_type === "difference",
    ),
);
const chipInput = computed(() => ({
  status: inv.value.status,
  kind: inv.value.kind,
  balance: balance.value,
  substituted_by: settlement.value?.substituted_by ?? null,
  rectified: rectified.value,
}));
const sharedWith = computed(() => settlement.value?.shared_with ?? []);
const substitutedBy = computed(() => settlement.value?.substituted_by ?? null);

// Cobrar, devolver, reclamar y anular: solo una emitida sin sustituir y con suscripción.
const canMove = computed(() => issued.value && !substitutedBy.value && !store.readOnly);
const toCollect = computed(
  () => balance.value?.status === "pending" || balance.value?.status === "partially_paid",
);
const toRefund = computed(() => balance.value?.status === "refund_due");
const canClaim = computed(
  () => canMove.value && balance.value !== null && balance.value.days_overdue !== null,
);
const sharePrimary = computed(() => !canMove.value || (!toCollect.value && !toRefund.value));
const paymentSheet = ref<"payment" | "refund" | null>(null);
const claimOpen = ref(false);
const notice = ref("");
const noticeEl = ref<HTMLElement | null>(null);
const revision = ref(0);

async function onUpdated(updated: Invoice, message: string) {
  paymentSheet.value = null;
  revision.value++;
  emit("updated", updated);
  notice.value = message;
  await nextTick();
  noticeEl.value?.focus();
}

const headline = computed(() => {
  const b = balance.value;
  if (!b) return "";
  switch (b.status) {
    case "pending":
    case "partially_paid":
      return t("invoices.balance.pending", { amount: formatMoney(b.pending) });
    case "refund_due":
      return t("invoices.balance.refund", { amount: formatMoney(b.refundable) });
    case "paid":
      return t("invoices.balance.paid");
    default:
      return t("invoices.balance.nothing");
  }
});

const rows = computed<AmountRow[]>(() =>
  inv.value.lines.map((l) => ({
    id: String(l.position),
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unit_price,
    discount: l.discount_pct,
    amount: l.amount,
  })),
);

const menuItems = computed<MenuItem[]>(() => {
  const items: MenuItem[] = [];
  if (issued.value && !store.readOnly) {
    items.push({ key: "correct", label: t("invoices.detail.correct") });
  }
  if (issued.value) items.push({ key: "download", label: t("invoices.detail.download") });
  if (inv.value.quote) items.push({ key: "quote", label: t("invoices.detail.viewQuote") });
  return items;
});
function onMenu(key: string) {
  if (key === "correct") {
    void router.push({ name: "invoice-correct", params: { id: inv.value.id } });
  } else if (key === "download") {
    void router.push({ name: "invoice-pdf", params: { id: inv.value.id } });
  } else if (key === "quote" && inv.value.quote) {
    void router.push({ name: "quote", params: { id: inv.value.quote.id } });
  }
}

onMounted(async () => {
  if (!justIssued.value) return;
  const query = { ...route.query };
  delete query.emitida;
  void router.replace({ query });
  await nextTick();
  title.value?.focus();
});
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <div class="flex items-center justify-between gap-2">
        <RouterLink
          :to="{ name: 'invoices' }"
          class="focus-ring inline-flex min-h-11 items-center rounded-full px-3 font-semibold"
        >
          ‹ {{ t("invoices.back") }}
        </RouterLink>
        <MoreMenu
          v-if="menuItems.length"
          :label="t('invoices.detail.menuLabel')"
          :button-label="t('invoices.more')"
          :items="menuItems"
          @select="onMenu"
        />
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <h1
          ref="title"
          tabindex="-1"
          class="num inline-flex items-center gap-2 font-display text-2xl text-text outline-none focus-visible:outline-2"
        >
          <template v-if="issued">
            <svg
              class="h-6 w-6 shrink-0"
              viewBox="0 0 20 20"
              fill="currentColor"
              aria-hidden="true"
              data-testid="lock"
            >
              <path
                fill-rule="evenodd"
                d="M10 2a4 4 0 0 0-4 4v2H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-1V6a4 4 0 0 0-4-4Zm2 6V6a2 2 0 1 0-4 0v2h4Z"
              />
            </svg>
            <span class="sr-only">{{ t("invoices.issuedSr") }}: </span>{{ inv.number }}
          </template>
          <template v-else>{{ t("invoices.draftTitle") }}</template>
        </h1>
        <InvoiceChips v-if="issued" :invoice="chipInput" />
        <BaseBadge v-else tone="draft" icon="pencil">{{ t("invoices.chip.draft") }}</BaseBadge>
      </div>
      <p class="break-words font-semibold text-text">{{ inv.customer.name }}</p>
      <p v-if="issued" class="text-sm text-text">
        {{ t("invoices.detail.issuedOn", { date: formatDate(inv.issue_date) }) }}
        <template v-if="inv.due_date">
          · {{ t("invoices.detail.dueOn", { date: formatDate(inv.due_date) }) }}
        </template>
      </p>
      <p v-if="inv.correction" class="text-sm text-text">
        {{
          t("invoices.detail.corrective", {
            numbers: inv.correction.rectified.map((r) => r.number).join(", "),
          })
        }}
      </p>
    </header>

    <BaseAlert
      v-if="justIssued"
      tone="success"
      :title="t('invoices.issue.done', { number: inv.number })"
    >
      <template #actions>
        <LinkButton
          variant="secondary"
          :to="{ name: 'invoice-pdf', params: { id: inv.id }, query: { compartir: '1' } }"
        >
          {{ t("invoices.issue.sharePdf") }}
        </LinkButton>
        <BaseButton
          v-if="inv.phase === 'advance' && canMove && toCollect"
          write
          variant="secondary"
          @click="paymentSheet = 'payment'"
        >
          {{ t("invoices.issue.registerPayment") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <div v-if="notice" ref="noticeEl" tabindex="-1" class="outline-none" data-testid="notice">
      <BaseAlert tone="success" :title="notice" />
    </div>
    <BaseAlert
      v-if="substitutedBy"
      tone="info"
      :title="t('invoices.balance.substituted', { number: substitutedBy.number })"
    >
      <template #actions>
        <LinkButton variant="secondary" :to="{ name: 'invoice', params: { id: substitutedBy.id } }">
          {{ substitutedBy.number }}
        </LinkButton>
      </template>
    </BaseAlert>

    <section
      v-if="balance && !substitutedBy"
      class="flex flex-col gap-1 rounded-md border-2 border-issued bg-issued-bg p-4"
      data-testid="balance"
    >
      <p class="num font-display text-2xl text-text">{{ headline }}</p>
      <p class="num text-text">
        {{ t("invoices.balance.total", { total: formatMoney(balance.collectible) }) }} ·
        {{ t("invoices.balance.paidAmount", { amount: formatMoney(balance.paid) }) }}
      </p>
      <p v-if="inv.guarantee && Number(inv.totals.guarantee) > 0" class="text-sm text-text">
        {{
          t("invoices.balance.guarantee", {
            amount: formatMoney(inv.totals.guarantee),
            date: formatDate(inv.guarantee.due_date),
          })
        }}
      </p>
      <p v-for="r in sharedWith" :key="r.id" class="text-sm text-text">
        {{ t("invoices.balance.sharedWith") }}
        <RouterLink
          :to="{ name: 'invoice', params: { id: r.id } }"
          class="focus-ring inline-flex min-h-11 items-center font-semibold text-text underline"
        >
          {{ r.number }}
        </RouterLink>
      </p>
      <div v-if="canMove && (toCollect || toRefund || canClaim)" class="mt-2 flex flex-wrap gap-2">
        <BaseButton v-if="toCollect" write @click="paymentSheet = 'payment'">
          {{ t("invoices.detail.registerPayment") }}
        </BaseButton>
        <BaseButton v-else-if="toRefund" write @click="paymentSheet = 'refund'">
          {{ t("invoices.detail.registerRefund") }}
        </BaseButton>
        <BaseButton v-if="canClaim" variant="secondary" @click="claimOpen = true">
          {{ t("invoices.detail.claim") }}
        </BaseButton>
      </div>
    </section>

    <InvoiceMovements
      v-if="issued && settlement"
      :invoice="inv"
      :can-void="canMove"
      @updated="onUpdated"
    />

    <BaseDisclosure :label="t('invoices.detail.lines')">
      <div class="flex flex-col gap-4">
        <AmountTable :rows="rows" :caption="t('invoices.detail.lines')" />
        <InvoiceTotals :invoice="inv" />
      </div>
    </BaseDisclosure>
    <InvoiceHistory :invoice-id="inv.id" :revision="revision" />

    <PaymentSheet
      v-if="paymentSheet"
      :invoice="inv"
      :kind="paymentSheet"
      @saved="onUpdated"
      @cancel="paymentSheet = null"
    />
    <ReminderSheet v-if="claimOpen" :invoice="inv" @close="claimOpen = false" />

    <StickyBar :label="t('invoices.detail.actions')">
      <div class="flex w-full flex-wrap gap-2 lg:justify-end">
        <LinkButton
          v-if="issued"
          size="lg"
          class="flex-1 lg:flex-none"
          :variant="sharePrimary ? 'primary' : 'secondary'"
          :to="{ name: 'invoice-pdf', params: { id: inv.id }, query: { compartir: '1' } }"
        >
          {{ t("invoices.detail.sharePdf") }}
        </LinkButton>
        <LinkButton
          variant="secondary"
          size="lg"
          class="flex-1 lg:flex-none"
          :to="{ name: 'invoice-pdf', params: { id: inv.id } }"
        >
          {{ t("invoices.detail.viewPdf") }}
        </LinkButton>
      </div>
    </StickyBar>
  </main>
</template>
