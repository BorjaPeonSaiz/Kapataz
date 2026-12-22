<script setup lang="ts">
// Editor del borrador de factura (docs/08 §8.2 y §9). Se guarda solo (useInvoiceDraft). Título
// «Borrador de factura», sin número en ningún sitio (CA-FA-13). El IVA es un resultado (CA-FA-16);
// la inversión solo se ofrece con una empresa y la garantía solo en la completa y en la final
// (CA-FA-17); la retención va vacía y ofrece la última sin aplicarla (CA-FA-18).
//
// Emitir: «Revisar y emitir» guarda, pide el resumen y, si falta algo, enseña la lista con su
// «Completar» en vez de la hoja (CA-FA-20). En la cuenta normal no se emite: el botón fiscal está,
// deshabilitado, con el motivo y el camino a la demostración (RN-13, CA-FA-09).
//
// Fases (§8.3): en un anticipo solo se cambian lo cobrado y el texto de su línea. En la final, si
// lo hecho es menos que lo facturado, el primario es «Preparar rectificativa»; si es igual, «Dar
// la obra por facturada» (CA-FA-31). Si la obra tiene otro borrador, se enlaza (CA-FA-32).
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteLeave, onBeforeRouteUpdate, RouterLink, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MissingDataPanel from "@/components/base/MissingDataPanel.vue";
import MoreMenu from "@/components/base/MoreMenu.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import CustomerSheet, { type CustomerField } from "@/features/customers/CustomerSheet.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { getProfessional } from "@/features/profile/api";
import { formatMoney, formatQuantity } from "@/lib/format";
import { addMonths, spainToday } from "@/lib/spainDate";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import {
  closeQuoteBilling,
  correctOverbilling,
  deleteInvoiceDraft,
  getQuoteBilling,
  type Invoice,
  type QuoteBilling,
} from "./api";
import CustomerChangeSheet from "./CustomerChangeSheet.vue";
import InvoiceLineCard from "./InvoiceLineCard.vue";
import InvoiceTotals from "./InvoiceTotals.vue";
import IssueSheet from "./IssueSheet.vue";
import SignedAmount from "./SignedAmount.vue";
import { isPriorLine, type LineForm } from "./invoiceForm";
import { useInvoiceDraft } from "./useInvoiceDraft";
import { useIssue } from "./useIssue";

const RECIPIENTS = ["private", "community", "rented_dwelling", "business"] as const;
const GUARANTEE_MONTHS = [6, 12, 24] as const;

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ refresh: [] }>();

const { t } = useI18n();
const router = useRouter();
const store = useQuotesStore();
const session = useSessionStore();
const draft = useInvoiceDraft(props.invoice);
const issue = useIssue(() => draft.invoice.value.id);
const form = draft.form;
const uid = useId();

const root = ref<HTMLElement | null>(null);
const title = ref<HTMLElement | null>(null);
const addButton = ref<InstanceType<typeof BaseButton> | null>(null);
const openKey = ref<string | null>(null);
const dataOpen = ref(true);
const optionsOpen = ref(false);
const sheet = ref<"delete" | "leave" | "demo" | null>(null);
const customerSheet = ref<{ focus?: CustomerField } | null>(null);
const changeCustomer = ref(false);
const actionError = ref("");
const busy = ref(false);
const paymentDays = ref<number | null>(null);
let leaveResolve: ((leave: boolean) => void) | null = null;
let leaving = false;

const inv = computed(() => draft.invoice.value);
const frozen = draft.readonly;
const fromQuote = computed(() => inv.value.quote !== null);
const canIssue = computed(() => session.user?.can_issue === true);
const heading = computed(() =>
  inv.value.phase && inv.value.phase !== "full"
    ? t("invoices.draftTitlePhase", { phase: t(`invoices.phase.${inv.value.phase}`) })
    : t("invoices.draftTitle"),
);
const showDwelling = computed(
  () => form.recipientType !== null && form.recipientType !== "business",
);
const isBusiness = computed(() => form.recipientType === "business");
const allowsGuarantee = computed(() => inv.value.phase === "full" || inv.value.phase === "final");
const priorLines = computed(() => inv.value.lines.filter(isPriorLine));
const customerIncomplete = computed(() =>
  inv.value.missing.some((m) => m === "recipient_tax_id" || m === "recipient_address"),
);
const lastWithholding = computed(() => {
  const pct = inv.value.last_withholding_pct;
  return pct && isBusiness.value && !form.withholding.trim() ? formatQuantity(pct) : null;
});
const pendingVat = computed(() => draft.totals.value.vat_status === "pending");
const totalLabel = computed(() =>
  pendingVat.value ? t("invoices.totals.totalNoVat") : t("invoices.totals.total"),
);
const totalValue = computed(() =>
  formatMoney(pendingVat.value ? draft.totals.value.base : draft.totals.value.total),
);
const showStatusAction = computed(() =>
  ["offline", "error", "invalid"].includes(draft.saveState.value),
);
const menuItems = computed(() =>
  store.readOnly ? [] : [{ key: "delete", label: t("invoices.editor.delete.menu") }],
);

// --- Lo que falta para emitir ------------------------------------------------------------

const missingItems = computed(() =>
  (issue.phase.value === "missing" ? (issue.summary.value?.missing ?? []) : []).map((key) => ({
    key,
    label: t(`invoices.missing.${key}`),
  })),
);
const seriesClash = computed(() =>
  issue.phase.value === "missing" ? (issue.summary.value?.series_clash ?? null) : null,
);
const backHere = computed(
  () => router.resolve({ name: "invoice", params: { id: inv.value.id } }).fullPath,
);

async function focusData(field: string) {
  dataOpen.value = true;
  if (
    [
      "withholding",
      "guarantee",
      "dueDate",
      "operationDate",
      "guarantee_due_date",
      "due_date",
    ].includes(field)
  ) {
    optionsOpen.value = true;
  }
  await nextTick();
  root.value
    ?.querySelector<HTMLElement>(
      `[data-field="${field}"] input, [data-field="${field}"] textarea, [data-field="${field}"] select`,
    )
    ?.focus();
}

async function complete(key: string) {
  switch (key) {
    case "issuer_name":
    case "issuer_tax_id":
    case "issuer_address":
      await router.push({ name: "profile", query: { campo: key, volver: backHere.value } });
      return;
    case "recipient_tax_id":
      customerSheet.value = { focus: "taxId" };
      return;
    case "recipient_address":
      customerSheet.value = { focus: "address" };
      return;
    case "lines":
      await addLine();
      return;
    case "due_date":
      form.dueManual = true;
      await focusData("dueDate");
      return;
    case "guarantee_due_date":
      await focusData("guarantee");
      return;
    default:
      await focusData(key);
  }
}

// --- Líneas ---------------------------------------------------------------------------------

const lineEl = (key: string) => root.value?.querySelector<HTMLElement>(`[data-line-key="${key}"]`);
const fieldEl = (key: string, field: string) =>
  lineEl(key)?.querySelector<HTMLElement>(`[data-field="${field}"] input`);

async function openLine(key: string, field?: string) {
  openKey.value = key;
  if (!field) return;
  await nextTick();
  fieldEl(key, field)?.focus();
}

async function addLine() {
  const key = draft.addLine();
  await openLine(key, "description");
}

async function removeLine(key: string) {
  const { next } = draft.removeLine(key);
  if (openKey.value === key) openKey.value = null;
  await nextTick();
  const target = next ? lineEl(next)?.querySelector<HTMLElement>("button") : null;
  (target ?? (addButton.value?.$el as HTMLElement | undefined))?.focus();
}

async function moveLine(key: string, delta: -1 | 1) {
  draft.moveLine(key, delta);
  await nextTick();
  lineEl(key)?.querySelector<HTMLElement>("button")?.focus();
}

const lineErrors = (line: LineForm) => ({
  description: draft.lineError(line.key, "description"),
  quantity: draft.lineError(line.key, "quantity"),
  unitPrice: draft.lineError(line.key, "unitPrice"),
  discount: draft.lineError(line.key, "discount"),
});

async function focusFirstError() {
  const first = draft.errors.value.keys().next().value;
  if (!first) return;
  if (!first.startsWith("line:")) {
    await focusData(first);
    return;
  }
  const [, key = "", field = ""] = first.split(":");
  await openLine(key, field);
}

async function saveNow() {
  if (!(await draft.saveNow())) await focusFirstError();
}

// --- Opciones -------------------------------------------------------------------------------

function useLastWithholding() {
  const pct = inv.value.last_withholding_pct;
  if (!pct) return;
  form.withholding = formatQuantity(pct);
  draft.commit();
}

/** La garantía hasta dentro de unos meses, contados desde hoy en España (R8-F-14). */
function guaranteeIn(months: number) {
  form.guaranteeDate = addMonths(spainToday(), months);
  draft.commit();
}

function clearGuarantee() {
  form.guaranteeRate = "";
  form.guaranteeDate = "";
  draft.commit();
}

// --- Emitir ---------------------------------------------------------------------------------

async function review() {
  actionError.value = "";
  if (!(await draft.flush())) {
    draft.attempted.value = true;
    await focusFirstError();
    return;
  }
  await issue.review();
}

async function confirmIssue() {
  const outcome = await issue.confirm();
  if (!outcome) return;
  if ("conflict" in outcome) {
    draft.conflict.value = "modified";
    draft.saveState.value = "conflict";
    return;
  }
  leaving = true;
  await router.push({
    name: "invoice",
    params: { id: outcome.issued.id },
    query: { emitida: "1" },
  });
  emit("refresh");
}

async function checkAgain() {
  const outcome = await issue.check();
  if (outcome && "issued" in outcome) {
    leaving = true;
    await router.push({ name: "invoice", params: { id: outcome.issued.id } });
    emit("refresh");
  }
}

// --- Cliente ---------------------------------------------------------------------------------

/** Otro cliente para una factura suelta: se guarda como cualquier otro cambio del borrador. */
async function onCustomerChosen(customer: { id: string }) {
  changeCustomer.value = false;
  if (customer.id === inv.value.customer.id) return;
  form.customerId = customer.id;
  await draft.flush();
  if (issue.phase.value === "missing") await issue.review();
}

async function onCustomerSaved() {
  customerSheet.value = null;
  await draft.flush();
  await draft.reload();
  if (issue.phase.value === "missing") await issue.review();
}

// --- Borrar ---------------------------------------------------------------------------------

async function onMenu(key: string) {
  actionError.value = "";
  if (key === "delete") sheet.value = "delete";
}

async function deleteDraft() {
  if (busy.value) return;
  busy.value = true;
  await draft.settle();
  const r = store.observe(await deleteInvoiceDraft(inv.value.id, inv.value.lock_version));
  busy.value = false;
  sheet.value = null;
  if (!r.ok) {
    if (r.type === PROBLEM.invoiceModified) {
      draft.conflict.value = "modified";
      draft.saveState.value = "conflict";
    } else actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  leaving = true;
  await router.push({ name: "invoices" });
}

// --- Fases: anticipo, final y otros borradores de la obra -------------------------------------

const isAdvance = computed(() => form.advance);
const outcome = computed(() => inv.value.final?.outcome ?? null);
// Lo facturado de más: la base negativa de la final, sin el signo (no es un cálculo).
const overbilledBy = computed(() => formatMoney(inv.value.totals.base.replace(/^-/, "")));
const corrections = computed(() => (inv.value.final?.corrections ?? []).flatMap((c) => c.invoices));
const phaseAction = computed(() =>
  store.readOnly || frozen.value
    ? null
    : outcome.value === "overbilled"
      ? "correct"
      : outcome.value === "settled"
        ? "close"
        : null,
);
const siblings = ref<QuoteBilling["invoices"]>([]);

async function loadSiblings() {
  const quote = inv.value.quote;
  if (!quote) return;
  const r = await getQuoteBilling(quote.id);
  if (r.ok) {
    siblings.value = r.data.invoices.filter((i) => i.status === "draft" && i.id !== inv.value.id);
  }
}

function phaseFailure(r: { type?: string; reason?: string; offline?: true }) {
  if (r.type === PROBLEM.invoiceModified) {
    draft.conflict.value = "modified";
    draft.saveState.value = "conflict";
  } else if (r.reason) {
    actionError.value =
      r.type === PROBLEM.correctionUnavailable
        ? t(`invoices.correct.reason.${r.reason}`)
        : t(`invoices.billing.reason.${r.reason}`);
  } else {
    actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  }
}

/** Facturado de más: las rectificativas, una por tipo de IVA, en vez de la final (RN-F-12). */
async function prepareCorrection() {
  if (busy.value) return;
  actionError.value = "";
  // Ocupado ya durante el guardado: un segundo toque no prepara otra rectificativa (R8-F-08).
  busy.value = true;
  if (!(await draft.flush())) {
    busy.value = false;
    return;
  }
  const r = await correctOverbilling(inv.value.id, draft.invoice.value.lock_version);
  busy.value = false;
  if (!r.ok) {
    store.observe(r);
    phaseFailure(r);
    return;
  }
  const first = r.data.items[0];
  if (!first) return;
  leaving = true;
  await router.push({ name: "invoice", params: { id: first.id } });
}

/** Lo hecho es justo lo facturado: el presupuesto pasa a facturado sin emitir nada (E3). */
async function closeBilling() {
  const quote = inv.value.quote;
  if (busy.value || !quote) return;
  actionError.value = "";
  busy.value = true;
  if (!(await draft.flush())) {
    busy.value = false;
    return;
  }
  const send = () =>
    closeQuoteBilling(quote.id, {
      final_draft_id: inv.value.id,
      lock_version: draft.invoice.value.lock_version,
    });
  let r = await send();
  // Una rectificativa emitida después cambia lo que resta: se guarda otra vez y se repite.
  if (!r.ok && r.reason === "prior_invoices_changed" && (await draft.resave())) {
    if (draft.invoice.value.final?.outcome === "settled") r = await send();
  }
  busy.value = false;
  if (!r.ok) {
    store.observe(r);
    phaseFailure(r);
    return;
  }
  leaving = true;
  await router.push({ name: "quote-billing", params: { id: quote.id } });
}

// --- Conflicto -------------------------------------------------------------------------------

async function reload() {
  const next = await draft.reload();
  if (!next) return;
  if (next.status !== "draft") {
    leaving = true;
    emit("refresh");
    return;
  }
  openKey.value = null;
  await nextTick();
  title.value?.focus();
}

// --- Salir con cambios sin guardar -------------------------------------------------------------

function askLeave(): Promise<boolean> {
  sheet.value = "leave";
  return new Promise((resolve) => {
    leaveResolve = resolve;
  });
}
function answerLeave(leave: boolean) {
  sheet.value = null;
  leaveResolve?.(leave);
  leaveResolve = null;
}
async function canLeave(): Promise<boolean> {
  return leaving || (await draft.flush()) || askLeave();
}
onBeforeRouteLeave(canLeave);
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || canLeave());

function onBeforeUnload(event: BeforeUnloadEvent) {
  if (draft.dirty.value && !leaving) event.preventDefault();
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

onMounted(async () => {
  const r = await getProfessional();
  if (r.ok) paymentDays.value = r.data.payment_days;
});
onMounted(loadSiblings);
</script>

<template>
  <main id="contenido" ref="root" class="mx-auto max-w-column p-4 pb-40 lg:pb-6">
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
          :label="t('invoices.editor.menuLabel')"
          :button-label="t('invoices.more')"
          :items="menuItems"
          @select="onMenu"
        />
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <h1
          ref="title"
          tabindex="-1"
          class="font-display text-2xl text-text outline-none focus-visible:outline-2"
        >
          {{ heading }}
        </h1>
        <BaseBadge tone="draft" icon="pencil">{{ t("invoices.chip.draft") }}</BaseBadge>
      </div>
      <p class="text-sm text-muted">{{ t("invoices.noNumber") }}</p>
      <div class="flex flex-wrap items-center gap-2">
        <p
          role="status"
          aria-live="off"
          class="text-sm"
          :class="
            ['offline', 'invalid'].includes(draft.saveState.value)
              ? 'font-semibold text-warning'
              : 'text-muted'
          "
          data-testid="save-status"
        >
          {{ draft.statusText.value }}
        </p>
        <BaseButton v-if="showStatusAction && !frozen" variant="ghost" @click="saveNow()">
          {{ t("quotes.editor.save.saveNow") }}
        </BaseButton>
      </div>
      <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="live">
        {{ draft.announcement.value }}
      </p>
    </header>

    <div class="mt-3 flex flex-col gap-3">
      <BaseAlert
        v-if="draft.saveState.value === 'error'"
        tone="danger"
        :title="t('quotes.editor.save.error')"
      >
        {{ t(draft.saveErrorKey.value) }}
        <template #actions>
          <BaseButton variant="secondary" @click="draft.retry()">
            {{ t("quotes.editor.save.retry") }}
          </BaseButton>
        </template>
      </BaseAlert>
      <BaseAlert v-if="actionError" tone="danger" :title="actionError" />
      <BaseAlert
        v-if="issue.error.value && issue.phase.value !== 'sheet'"
        tone="danger"
        :title="issue.error.value"
      />
      <BaseAlert
        v-if="draft.conflict.value === 'modified'"
        tone="danger"
        :title="t('invoices.editor.conflict.title')"
      >
        {{ t("invoices.editor.conflict.body") }}
        <p v-if="draft.saveErrorKey.value" class="mt-2 font-semibold">
          {{ t(draft.saveErrorKey.value) }}
        </p>
        <template #actions>
          <BaseButton :loading="draft.reloading.value" @click="reload">
            {{ t("invoices.editor.conflict.reload") }}
          </BaseButton>
        </template>
      </BaseAlert>
      <BaseAlert
        v-if="draft.conflict.value === 'issued'"
        tone="danger"
        :title="t('invoices.editor.conflict.issued')"
      >
        <template #actions>
          <BaseButton @click="emit('refresh')">{{ t("invoices.editor.conflict.view") }}</BaseButton>
        </template>
      </BaseAlert>

      <BaseAlert
        v-if="siblings.length"
        tone="info"
        :title="t('invoices.editor.siblings', siblings.length)"
        data-testid="siblings"
      >
        <template #actions>
          <LinkButton
            v-for="s in siblings"
            :key="s.id"
            variant="secondary"
            :to="{ name: 'invoice', params: { id: s.id } }"
          >
            {{
              s.kind === "corrective"
                ? t("invoices.editor.siblingCorrective")
                : t("invoices.editor.siblingPhase", {
                    phase: t(`invoices.phase.${s.phase ?? "full"}`),
                  })
            }}
          </LinkButton>
        </template>
      </BaseAlert>
      <BaseAlert
        v-if="outcome === 'overbilled'"
        tone="warning"
        :title="t('invoices.editor.final.overbilled', { amount: overbilledBy })"
        data-testid="final-overbilled"
      >
        <p v-if="corrections.length">{{ t("invoices.editor.final.corrections") }}</p>
        <ul v-if="corrections.length" class="mt-1 flex flex-col gap-1">
          <li v-for="c in corrections" :key="c.invoice_id" class="flex justify-between gap-3">
            <span class="num">{{ c.number }}</span>
            <SignedAmount :value="c.base" />
          </li>
        </ul>
      </BaseAlert>
      <BaseAlert
        v-if="outcome === 'settled'"
        tone="info"
        :title="t('invoices.editor.final.settled')"
        data-testid="final-settled"
      >
        {{ t("invoices.editor.final.settledHelp") }}
      </BaseAlert>

      <BaseAlert
        v-if="issue.phase.value === 'checking'"
        tone="info"
        :title="t('invoices.issue.checking')"
      />
      <BaseAlert
        v-if="issue.phase.value === 'unknown'"
        tone="warning"
        :title="t('invoices.issue.checkFailed')"
        data-testid="issue-unknown"
      >
        <template #actions>
          <BaseButton variant="secondary" @click="checkAgain">
            {{ t("invoices.issue.checkAgain") }}
          </BaseButton>
        </template>
      </BaseAlert>

      <BaseAlert
        v-if="seriesClash"
        tone="warning"
        :title="t('invoices.missing.seriesClash', { example: seriesClash.example })"
      >
        <template #actions>
          <LinkButton
            variant="secondary"
            :to="{ name: 'profile', query: { campo: 'series', volver: backHere } }"
          >
            {{ t("invoices.missing.seriesClashAction") }}
          </LinkButton>
        </template>
      </BaseAlert>
      <MissingDataPanel
        :title="t('invoices.missing.title')"
        :note="t('invoices.missing.none')"
        :complete-label="t('invoices.missing.complete')"
        :items="missingItems"
        @complete="complete"
      />
    </div>

    <div class="mt-4 lg:grid lg:grid-cols-[1fr_22rem] lg:items-start lg:gap-8">
      <div class="flex min-w-0 flex-col gap-4">
        <BaseDisclosure v-model="dataOpen" :label="t('invoices.editor.data')">
          <div class="flex flex-col gap-4" data-testid="invoice-data">
            <div class="flex flex-col gap-1">
              <span class="text-sm font-medium text-text">{{ t("invoices.editor.customer") }}</span>
              <p class="break-words text-text" data-testid="customer-name">
                {{ inv.customer.name }}
              </p>
              <p v-if="customerIncomplete" class="text-sm font-semibold text-warning">
                <span aria-hidden="true">(!)</span> {{ t("invoices.editor.customerMissing") }}
              </p>
              <p v-if="inv.quote" class="text-sm text-muted">
                {{ t("invoices.editor.customerFromQuote", { number: inv.quote.number }) }}
              </p>
              <div v-if="!frozen && !store.readOnly" class="flex flex-wrap gap-2">
                <BaseButton variant="secondary" @click="customerSheet = {}">
                  {{ t("customerSheet.edit") }}
                </BaseButton>
                <BaseButton v-if="!inv.quote" variant="ghost" @click="changeCustomer = true">
                  {{ t("invoices.editor.customerChange") }}
                </BaseButton>
              </div>
            </div>

            <div class="flex flex-col gap-1" data-field="description">
              <label :for="`${uid}-desc`" class="text-sm font-medium text-text">
                {{ t("invoices.editor.description") }}
              </label>
              <textarea
                :id="`${uid}-desc`"
                v-model="form.description"
                rows="3"
                maxlength="500"
                :readonly="frozen"
                :aria-describedby="`${uid}-desc-help`"
                class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text read-only:bg-surface-alt"
                @focusout="draft.commit()"
              />
              <p :id="`${uid}-desc-help`" class="text-sm text-muted">
                {{ t("invoices.editor.descriptionHelp") }}
              </p>
            </div>

            <div v-if="fromQuote" class="flex flex-col gap-1" data-testid="recipient-from-quote">
              <span class="text-sm font-medium text-text">
                {{ t("invoices.editor.recipient.legend") }}
              </span>
              <p class="text-text">
                {{
                  form.recipientType
                    ? t(`invoices.editor.recipient.${form.recipientType}`)
                    : t("quotes.detail.recipient.pending")
                }}
                <template v-if="showDwelling && form.dwelling !== null">
                  · {{ t("invoices.editor.dwelling.legend") }}:
                  {{
                    form.dwelling
                      ? t("invoices.editor.dwelling.yes")
                      : t("invoices.editor.dwelling.no")
                  }}
                </template>
              </p>
              <RouterLink
                v-if="inv.quote"
                :to="{ name: 'quote', params: { id: inv.quote.id } }"
                class="focus-ring inline-flex min-h-11 items-center self-start font-semibold"
              >
                {{ t("invoices.editor.recipient.fromQuote", { number: inv.quote.number }) }}
              </RouterLink>
            </div>
            <template v-else>
              <fieldset class="flex flex-col gap-1" data-field="recipient_type" :disabled="frozen">
                <legend class="text-sm font-medium text-text">
                  {{ t("invoices.editor.recipient.legend") }}
                </legend>
                <label
                  v-for="r in RECIPIENTS"
                  :key="r"
                  class="flex min-h-11 cursor-pointer items-start gap-3 py-2 text-text"
                >
                  <input
                    v-model="form.recipientType"
                    type="radio"
                    :name="`${uid}-recipient`"
                    :value="r"
                    class="focus-ring mt-1 h-5 w-5 shrink-0"
                    :aria-describedby="r === 'rented_dwelling' ? `${uid}-rented-help` : undefined"
                    @change="draft.commit()"
                  />
                  <span class="flex flex-col">
                    {{ t(`invoices.editor.recipient.${r}`) }}
                    <span
                      v-if="r === 'rented_dwelling'"
                      :id="`${uid}-rented-help`"
                      class="text-sm text-muted"
                    >
                      {{ t("invoices.editor.recipient.rented_dwellingHelp") }}
                    </span>
                  </span>
                </label>
              </fieldset>
              <fieldset
                v-if="showDwelling"
                class="flex flex-col gap-1"
                data-field="dwelling_over_two_years"
                :disabled="frozen"
              >
                <legend class="text-sm font-medium text-text">
                  {{ t("invoices.editor.dwelling.legend") }}
                </legend>
                <div class="flex gap-4">
                  <label
                    v-for="v in [true, false]"
                    :key="String(v)"
                    class="flex min-h-11 cursor-pointer items-center gap-2 text-text"
                  >
                    <input
                      v-model="form.dwelling"
                      type="radio"
                      :name="`${uid}-dwelling`"
                      :value="v"
                      class="focus-ring h-5 w-5"
                      @change="draft.commit()"
                    />
                    {{ v ? t("invoices.editor.dwelling.yes") : t("invoices.editor.dwelling.no") }}
                  </label>
                </div>
              </fieldset>
            </template>

            <BaseDisclosure v-model="optionsOpen" :label="t('invoices.editor.moreOptions')">
              <div class="flex flex-col gap-4" data-testid="invoice-options">
                <div class="flex flex-col gap-2">
                  <BaseField
                    v-model="form.withholding"
                    data-field="withholding"
                    :label="t('invoices.editor.withholding.label')"
                    inputmode="decimal"
                    autocomplete="off"
                    :hint="t('invoices.editor.withholding.help')"
                    :error="draft.scalarError('withholding')"
                    :readonly="frozen"
                    @focusout="
                      draft.touch('withholding');
                      draft.commit();
                    "
                  />
                  <div
                    v-if="lastWithholding && !frozen"
                    class="flex flex-wrap items-center gap-2"
                    data-testid="last-withholding"
                  >
                    <p class="text-sm text-text">
                      {{ t("invoices.editor.withholding.last", { pct: lastWithholding }) }}
                    </p>
                    <BaseButton variant="secondary" @click="useLastWithholding">
                      {{ t("invoices.editor.withholding.use", { pct: lastWithholding }) }}
                    </BaseButton>
                  </div>
                </div>

                <div v-if="isBusiness" class="flex flex-col gap-1" data-testid="reverse-charge">
                  <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
                    <input
                      v-model="form.reverseCharge"
                      type="checkbox"
                      class="focus-ring h-5 w-5 shrink-0"
                      :disabled="frozen"
                      :aria-describedby="`${uid}-isp-help`"
                      @change="draft.commit()"
                    />
                    {{ t("invoices.editor.reverseCharge.label") }}
                  </label>
                  <p :id="`${uid}-isp-help`" class="text-sm text-muted">
                    {{ t("invoices.editor.reverseCharge.help") }}
                  </p>
                </div>

                <fieldset
                  v-if="allowsGuarantee"
                  class="flex flex-col gap-2"
                  data-field="guarantee"
                  data-testid="guarantee"
                  :disabled="frozen"
                >
                  <legend class="text-sm font-medium text-text">
                    {{ t("invoices.editor.guarantee.legend") }}
                  </legend>
                  <p class="text-sm text-muted">{{ t("invoices.editor.guarantee.help") }}</p>
                  <div class="grid grid-cols-2 gap-3">
                    <BaseField
                      v-model="form.guaranteeRate"
                      :label="t('invoices.editor.guarantee.rate')"
                      inputmode="decimal"
                      autocomplete="off"
                      @focusout="
                        draft.touch('guarantee');
                        draft.commit();
                      "
                    />
                    <BaseField
                      v-model="form.guaranteeDate"
                      type="date"
                      :label="t('invoices.editor.guarantee.until')"
                      autocomplete="off"
                      @focusout="
                        draft.touch('guarantee');
                        draft.commit();
                      "
                    />
                  </div>
                  <div class="flex flex-wrap gap-2">
                    <BaseButton
                      v-for="m in GUARANTEE_MONTHS"
                      :key="m"
                      variant="secondary"
                      @click="guaranteeIn(m)"
                    >
                      {{ t("invoices.editor.guarantee.months", { n: m }) }}
                    </BaseButton>
                    <BaseButton
                      v-if="form.guaranteeRate || form.guaranteeDate"
                      variant="ghost"
                      @click="clearGuarantee"
                    >
                      {{ t("invoices.editor.guarantee.clear") }}
                    </BaseButton>
                  </div>
                  <p v-if="draft.scalarError('guarantee')" class="text-sm text-danger">
                    {{ draft.scalarError("guarantee") }}
                  </p>
                </fieldset>

                <fieldset class="flex flex-col gap-1" :disabled="frozen" data-field="due_date">
                  <legend class="text-sm font-medium text-text">
                    {{ t("invoices.editor.due.legend") }}
                  </legend>
                  <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
                    <input
                      v-model="form.dueManual"
                      type="radio"
                      :name="`${uid}-due`"
                      :value="false"
                      class="focus-ring h-5 w-5"
                      @change="draft.commit()"
                    />
                    {{
                      paymentDays === 0
                        ? t("invoices.editor.due.cash")
                        : t("invoices.editor.due.auto", { days: paymentDays ?? 30 })
                    }}
                  </label>
                  <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
                    <input
                      v-model="form.dueManual"
                      type="radio"
                      :name="`${uid}-due`"
                      :value="true"
                      class="focus-ring h-5 w-5"
                      @change="draft.commit()"
                    />
                    {{ t("invoices.editor.due.manual") }}
                  </label>
                  <BaseField
                    v-if="form.dueManual"
                    v-model="form.dueDate"
                    data-field="dueDate"
                    type="date"
                    :label="t('invoices.editor.due.date')"
                    :error="draft.scalarError('dueDate')"
                    @focusout="
                      draft.touch('dueDate');
                      draft.commit();
                    "
                  />
                </fieldset>

                <BaseField
                  v-model="form.operationDate"
                  data-field="operationDate"
                  type="date"
                  :label="t('invoices.editor.operationDate.label')"
                  :hint="t('invoices.editor.operationDate.help')"
                  :error="draft.scalarError('operationDate')"
                  :readonly="frozen"
                  @focusout="
                    draft.touch('operationDate');
                    draft.commit();
                  "
                />
              </div>
            </BaseDisclosure>
          </div>
        </BaseDisclosure>

        <section class="flex flex-col gap-3" :aria-labelledby="`${uid}-lines`">
          <h2 :id="`${uid}-lines`" class="font-display text-xl text-text">
            {{ t("invoices.editor.lines.title") }}
          </h2>
          <BaseAlert
            v-if="draft.removed.value"
            tone="info"
            quiet
            :title="
              t('quotes.lines.removed', {
                concept: draft.removed.value.line.description || t('quotes.lines.untitled'),
              })
            "
          >
            <template #actions>
              <BaseButton variant="secondary" @click="draft.undoRemove()">
                {{ t("quotes.lines.undo") }}
              </BaseButton>
            </template>
          </BaseAlert>
          <BaseField
            v-if="isAdvance"
            v-model="form.grossAmount"
            data-field="grossAmount"
            :label="t('invoices.billing.advance.label')"
            :hint="t('invoices.billing.advance.help')"
            inputmode="decimal"
            autocomplete="off"
            :error="draft.scalarError('grossAmount')"
            :readonly="frozen"
            data-testid="advance-amount"
            @focusout="
              draft.touch('grossAmount');
              draft.commit();
            "
          />
          <p v-if="!form.lines.length" class="text-muted">{{ t("invoices.editor.lines.empty") }}</p>
          <ul v-else class="flex flex-col gap-2" :aria-label="t('invoices.editor.lines.title')">
            <InvoiceLineCard
              v-for="(line, i) in form.lines"
              :key="line.key"
              :data="line"
              :index="i"
              :count="form.lines.length"
              :open="openKey === line.key"
              :readonly="frozen"
              :errors="lineErrors(line)"
              :stale="draft.stale.value"
              :text-only="isAdvance"
              @toggle="openKey = openKey === line.key ? null : line.key"
              @remove="removeLine(line.key)"
              @move="(d) => moveLine(line.key, d)"
              @commit="draft.commit()"
              @touch="(f) => draft.touch(line.key, f)"
            />
          </ul>
          <div>
            <BaseButton
              v-if="!frozen && !isAdvance"
              ref="addButton"
              variant="secondary"
              @click="addLine"
            >
              + {{ t("invoices.editor.lines.add") }}
            </BaseButton>
          </div>
          <section
            v-if="priorLines.length"
            class="flex flex-col gap-1 rounded-md border border-border p-3"
            data-testid="prior-lines"
          >
            <h3 class="font-sans text-base font-semibold text-text">
              {{ t("invoices.editor.lines.priorLabel") }}
            </h3>
            <ul class="flex flex-col gap-1">
              <li
                v-for="l in priorLines"
                :key="l.position"
                class="flex items-baseline justify-between gap-3 text-text"
              >
                <span class="min-w-0 break-words">{{ l.description }}</span>
                <span class="num shrink-0">{{ formatMoney(l.amount) }}</span>
              </li>
            </ul>
          </section>
        </section>
      </div>

      <aside class="mt-6 flex flex-col gap-4 lg:sticky lg:top-4 lg:mt-0">
        <InvoiceTotals
          :invoice="inv"
          :calculating="draft.calculating.value"
          :stale="draft.stale.value"
          :completable="!frozen && !fromQuote"
          @complete="focusData"
        />
      </aside>
    </div>

    <StickyBar :label="t('invoices.editor.previewBar')" class="lg:mt-6">
      <div class="flex w-full flex-col gap-2">
        <div class="flex items-center justify-between gap-3">
          <p class="flex flex-col lg:hidden" :class="draft.stale.value ? 'opacity-60' : ''">
            <span class="text-sm text-muted">{{ totalLabel }}</span>
            <span class="num text-lg font-bold text-text">{{ totalValue }}</span>
          </p>
          <div class="flex flex-1 flex-wrap justify-end gap-2">
            <LinkButton :to="{ name: 'invoice-pdf', params: { id: inv.id } }" variant="secondary">
              {{ t("invoices.editor.preview") }}
            </LinkButton>
            <BaseButton
              v-if="phaseAction === 'correct'"
              size="lg"
              :loading="busy"
              data-testid="prepare-correction"
              @click="prepareCorrection"
            >
              {{ t("invoices.editor.final.prepareCorrection") }}
            </BaseButton>
            <BaseButton
              v-else-if="phaseAction === 'close'"
              size="lg"
              :loading="busy"
              data-testid="close-billing"
              @click="closeBilling"
            >
              {{ t("invoices.editor.final.close") }}
            </BaseButton>
            <BaseButton
              v-else-if="canIssue && !store.readOnly"
              size="lg"
              :loading="issue.phase.value === 'loading'"
              :disabled="
                frozen || issue.phase.value === 'checking' || issue.phase.value === 'unknown'
              "
              data-testid="review-issue"
              @click="review"
            >
              {{ t("invoices.editor.review") }}
            </BaseButton>
            <BaseButton
              v-else-if="!store.readOnly"
              variant="fiscal"
              size="lg"
              disabled
              :aria-describedby="`${uid}-cannot-issue`"
              data-testid="issue-disabled"
            >
              {{ t("invoices.issue.title") }}
            </BaseButton>
          </div>
        </div>
        <p
          v-if="!canIssue && !store.readOnly && !phaseAction"
          :id="`${uid}-cannot-issue`"
          class="flex flex-wrap items-center justify-end gap-2 text-sm text-text"
        >
          {{ t("invoices.editor.cannotIssue") }}
          <BaseButton variant="ghost" @click="sheet = 'demo'">
            {{ t("invoices.editor.goDemo") }}
          </BaseButton>
        </p>
      </div>
    </StickyBar>

    <IssueSheet
      v-if="
        (issue.phase.value === 'sheet' || issue.phase.value === 'issuing') && issue.summary.value
      "
      v-model:accepted="issue.accepted.value"
      :summary="issue.summary.value"
      :changed="issue.changed.value"
      :error="issue.error.value"
      :loading="issue.phase.value === 'issuing'"
      @confirm="confirmIssue"
      @cancel="issue.cancel()"
    />
    <ConfirmSheet
      v-if="sheet === 'delete'"
      danger
      :title="t('invoices.editor.delete.title')"
      :body="inv.quote ? t('invoices.editor.delete.bodyQuote') : t('invoices.editor.delete.body')"
      :confirm-label="t('invoices.editor.delete.confirm')"
      :cancel-label="t('invoices.editor.delete.cancel')"
      :loading="busy"
      @confirm="deleteDraft"
      @cancel="sheet = null"
    />
    <ConfirmSheet
      v-if="sheet === 'leave'"
      :title="t('quotes.editor.leave.title')"
      :body="t('quotes.editor.leave.body')"
      :confirm-label="t('quotes.editor.leave.leave')"
      :cancel-label="t('quotes.editor.leave.stay')"
      @confirm="answerLeave(true)"
      @cancel="answerLeave(false)"
    />
    <DemoEnterSheet v-if="sheet === 'demo'" @close="sheet = null" />
    <CustomerChangeSheet
      v-if="changeCustomer"
      @chosen="onCustomerChosen"
      @cancel="changeCustomer = false"
    />
    <CustomerSheet
      v-if="customerSheet"
      :customer-id="inv.customer.id"
      :focus="customerSheet.focus"
      @saved="onCustomerSaved"
      @cancel="customerSheet = null"
    />
  </main>
</template>
