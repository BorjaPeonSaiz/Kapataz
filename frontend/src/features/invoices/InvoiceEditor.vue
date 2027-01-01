<script setup lang="ts">
// Editor del borrador de factura (docs/08 §8.2 y §9). Se guarda solo (useInvoiceDraft). Título
// «Borrador de factura», sin número en ningún sitio (CA-FA-13). Los datos y las opciones están en
// InvoiceDataFields; las fases de la obra, en useInvoicePhase, y emitir, en useIssueFlow.
//
// Emitir: «Revisar y emitir» guarda, pide el resumen y, si falta algo, enseña la lista con su
// «Completar» en vez de la hoja (CA-FA-20). En un anticipo solo se cambian lo cobrado y el texto
// de su línea (§8.3).
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteUpdate, RouterLink, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import SupportText from "@/components/base/SupportText.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MissingDataPanel from "@/components/base/MissingDataPanel.vue";
import MoreMenu from "@/components/base/MoreMenu.vue";
import DraftStatus from "@/components/editor/DraftStatus.vue";
import LeaveSheet from "@/components/editor/LeaveSheet.vue";
import LineCard from "@/components/editor/LineCard.vue";
import LinesSection from "@/components/editor/LinesSection.vue";
import SaveDraftButton from "@/components/editor/SaveDraftButton.vue";
import SaveErrorAlert from "@/components/editor/SaveErrorAlert.vue";
import StickyTotal from "@/components/editor/StickyTotal.vue";
import { useLeaveGuard } from "@/components/editor/useLeaveGuard";
import { useLineCards } from "@/components/editor/useLineCards";
import CustomerSheet from "@/features/customers/CustomerSheet.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { deleteInvoiceDraft, type Invoice } from "./api";
import CustomerChangeSheet from "./CustomerChangeSheet.vue";
import InvoiceDataFields from "./InvoiceDataFields.vue";
import InvoicePhaseAlerts from "./InvoicePhaseAlerts.vue";
import InvoiceTotals from "./InvoiceTotals.vue";
import IssueAlerts from "./IssueAlerts.vue";
import IssueBar from "./IssueBar.vue";
import IssueSheet from "./IssueSheet.vue";
import { isPriorLine, type LineForm } from "./invoiceForm";
import { useInvoiceDraft } from "./useInvoiceDraft";
import { useInvoicePhase } from "./useInvoicePhase";
import { useIssueFlow } from "./useIssueFlow";

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ refresh: [] }>();

const { t } = useI18n();
const router = useRouter();
const store = useQuotesStore();
const draft = useInvoiceDraft(props.invoice);
const form = draft.form;
const { root, openKey, focusField, toggleLine, addLine, removeLine, moveLine, focusFirstError } =
  useLineCards(draft);

const title = ref<HTMLElement | null>(null);
const dataOpen = ref(true);
const optionsOpen = ref(false);
const sheet = ref<"delete" | "leave" | "demo" | null>(null);
const changeCustomer = ref(false);
const actionError = ref("");
const busy = ref(false);

const inv = computed(() => draft.invoice.value);
const frozen = draft.readonly;
const isAdvance = computed(() => form.advance);

const guard = useLeaveGuard({
  sheet,
  settled: () => draft.flush(),
  unsaved: () => draft.dirty.value,
});
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || guard.canLeave());

const { issue, customerSheet, missingItems, backHere, confirmIssue, checkAgain, completeParty } =
  useIssueFlow({
    invoice: () => inv.value,
    onConflict: () => draft.setConflict("modified"),
    onIssued: guard.release,
    refresh: () => emit("refresh"),
  });
const phase = useInvoicePhase(draft, { busy, actionError, onDone: guard.release });

const heading = computed(() =>
  inv.value.phase && inv.value.phase !== "full"
    ? t("invoices.draftTitlePhase", { phase: t(`invoices.phase.${inv.value.phase}`) })
    : t("invoices.draftTitle"),
);
const priorLines = computed(() => inv.value.lines.filter(isPriorLine));
const menuItems = computed(() =>
  store.readOnly ? [] : [{ key: "delete", label: t("invoices.editor.delete.menu") }],
);

// --- Lo que falta para emitir ------------------------------------------------------------

const seriesClash = computed(() =>
  issue.phase.value === "missing" ? (issue.summary.value?.series_clash ?? null) : null,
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
  focusField(field);
}

async function complete(key: string) {
  if (await completeParty(key)) return;
  switch (key) {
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

const lineErrors = (line: LineForm) => ({
  description: draft.lineError(line.key, "description"),
  quantity: draft.lineError(line.key, "quantity"),
  unitPrice: draft.lineError(line.key, "unitPrice"),
  discount: draft.lineError(line.key, "discount"),
});

const focusError = () => focusFirstError(draft.errors.value, focusData);

/** «Guardar»: si hay errores, el foco va al primero. */
async function saveNow(): Promise<boolean> {
  const saved = await draft.saveNow();
  if (!saved) await focusError();
  return saved;
}

// --- Emitir ---------------------------------------------------------------------------------

async function review() {
  actionError.value = "";
  if (!(await draft.flush())) {
    draft.attempted.value = true;
    await focusError();
    return;
  }
  await issue.review();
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
    if (r.type === PROBLEM.invoiceModified) draft.setConflict("modified");
    else actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  guard.release();
  await router.push({ name: "invoices" });
}

// --- Conflicto -------------------------------------------------------------------------------

async function reload() {
  const next = await draft.reload();
  if (!next) return;
  if (next.status !== "draft") {
    guard.release();
    emit("refresh");
    return;
  }
  openKey.value = null;
  await nextTick();
  title.value?.focus();
}
</script>

<template>
  <main id="contenido" ref="root" class="mx-auto max-w-column p-4 pb-0 lg:pb-6">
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
      <DraftStatus
        :state="draft.saveState.value"
        :text="draft.statusText.value"
        :announcement="draft.announcement.value"
      />
    </header>

    <div class="mt-3 flex flex-col gap-3">
      <SaveErrorAlert
        v-if="draft.saveState.value === 'error'"
        :error-key="draft.saveErrorKey.value"
        @retry="draft.retry()"
      />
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
          <SupportText :text="t(draft.saveErrorKey.value)" />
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

      <InvoicePhaseAlerts :invoice="inv" :siblings="phase.siblings.value" />
      <IssueAlerts :phase="issue.phase.value" @check="checkAgain" />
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
        <InvoiceDataFields
          v-model:open="dataOpen"
          v-model:options-open="optionsOpen"
          :draft="draft"
          @edit-customer="customerSheet = {}"
          @change-customer="changeCustomer = true"
        />

        <LinesSection
          :title="t('invoices.editor.lines.title')"
          :empty-text="t('invoices.editor.lines.empty')"
          :count="form.lines.length"
          :removed="draft.removed.value?.line.description ?? null"
          :add-label="frozen || isAdvance ? undefined : t('invoices.editor.lines.add')"
          @add="addLine"
          @undo="draft.undoRemove()"
        >
          <template v-if="isAdvance" #before>
            <BaseField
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
          </template>
          <LineCard
            v-for="(line, i) in form.lines"
            :key="line.key"
            :data="line"
            :index="i"
            :count="form.lines.length"
            :open="openKey === line.key"
            :readonly="frozen"
            :errors="lineErrors(line)"
            :stale="draft.stale.value"
            :text-only="isAdvance ? t('invoices.editor.advance.lineHelp') : undefined"
            data-testid="invoice-line"
            @toggle="toggleLine(line.key)"
            @remove="removeLine(line.key)"
            @move="(d) => moveLine(line.key, d)"
            @commit="draft.commit()"
            @touch="(f) => draft.touch(line.key, f)"
          >
            <!-- Solo se ve aquí: no sale en la factura. -->
            <template v-if="line.origin === 'additional'" #note>
              <p class="text-sm text-muted">{{ t("invoices.editor.lines.additional") }}</p>
            </template>
          </LineCard>
          <template v-if="priorLines.length" #after>
            <section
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
          </template>
        </LinesSection>
      </div>

      <aside class="mt-6 flex flex-col gap-4 lg:sticky lg:top-below-notices lg:mt-0">
        <InvoiceTotals
          :invoice="inv"
          :calculating="draft.calculating.value"
          :stale="draft.stale.value"
          :completable="!frozen && !inv.quote"
          @complete="focusData"
        />
      </aside>
    </div>

    <IssueBar
      :invoice-id="inv.id"
      :phase="issue.phase.value"
      :blocked="frozen"
      @review="review"
      @demo="sheet = 'demo'"
    >
      <template #total>
        <StickyTotal
          class="mr-auto lg:hidden"
          :totals="draft.totals.value"
          :stale="draft.stale.value"
        />
      </template>
      <template v-if="!store.readOnly" #save>
        <SaveDraftButton
          :save="saveNow"
          :unsaved="draft.dirty.value"
          :problem="draft.problem.value"
          :disabled="frozen || issue.maybeIssued.value"
        />
      </template>
      <template v-if="phase.action.value" #action>
        <BaseButton
          v-if="phase.action.value === 'correct'"
          write
          size="lg"
          :loading="busy"
          data-testid="prepare-correction"
          @click="phase.prepareCorrection"
        >
          {{ t("invoices.editor.final.prepareCorrection") }}
        </BaseButton>
        <BaseButton
          v-else
          write
          size="lg"
          :loading="busy"
          data-testid="close-billing"
          @click="phase.closeBilling"
        >
          {{ t("invoices.editor.final.close") }}
        </BaseButton>
      </template>
    </IssueBar>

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
      write
      danger
      :title="t('invoices.editor.delete.title')"
      :body="inv.quote ? t('invoices.editor.delete.bodyQuote') : t('invoices.editor.delete.body')"
      :confirm-label="t('invoices.editor.delete.confirm')"
      :cancel-label="t('invoices.editor.delete.cancel')"
      :loading="busy"
      @confirm="deleteDraft"
      @cancel="sheet = null"
    />
    <LeaveSheet v-if="sheet === 'leave'" @answer="guard.answer" />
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
