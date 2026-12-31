<script setup lang="ts">
// Borrador de una rectificativa (docs/08 §10.2, paso 3). En solo lectura salvo el motivo, que es
// obligatorio y ya viene escrito, y la descripción (E4). Para cambiar las cantidades, «Empezar de
// nuevo», que borra el borrador. Se emite con la misma hoja que el resto, que dice además qué
// pasará con el dinero (`balance_after`).
import { computed, nextTick, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import MissingDataPanel from "@/components/base/MissingDataPanel.vue";
import MoreMenu from "@/components/base/MoreMenu.vue";
import LeaveSheet from "@/components/editor/LeaveSheet.vue";
import SaveDraftButton from "@/components/editor/SaveDraftButton.vue";
import { useLeaveGuard } from "@/components/editor/useLeaveGuard";
import CustomerSheet from "@/features/customers/CustomerSheet.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import { deleteInvoiceDraft, saveCorrectiveDraft, type Invoice } from "./api";
import InvoiceTotals from "./InvoiceTotals.vue";
import IssueAlerts from "./IssueAlerts.vue";
import IssueBar from "./IssueBar.vue";
import IssueSheet from "./IssueSheet.vue";
import { useIssueFlow } from "./useIssueFlow";

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ refresh: [] }>();

const { t } = useI18n();
const router = useRouter();
const store = useQuotesStore();
const uid = useId();

const current = ref<Invoice>(props.invoice);
const inv = computed(() => current.value);
const reason = ref(props.invoice.correction?.reason ?? "");
const description = ref(props.invoice.description ?? "");
const saveState = ref<"saved" | "saving" | "error">("saved");
/** Por qué falló el último guardado. */
const saveError = ref("");
/** El último envío pudo llegar al servidor aunque no haya respuesta: hay que volver a mandarlo. */
const uncertain = ref(false);
const conflict = ref(false);
const actionError = ref("");
const busy = ref(false);
const sheet = ref<"restart" | "demo" | "leave" | null>(null);
const reasonError = ref("");
const reasonEl = ref<HTMLTextAreaElement | null>(null);

const rectified = computed(() => inv.value.correction?.rectified ?? []);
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
const menuItems = computed(() =>
  store.readOnly ? [] : [{ key: "restart", label: t("invoices.corrective.restart") }],
);
const dirty = () =>
  uncertain.value ||
  reason.value.trim() !== (inv.value.correction?.reason ?? "") ||
  (description.value.trim() || null) !== inv.value.description;
/** Por qué no se ha podido guardar, junto a «Guardar». */
const problem = computed(() => {
  if (conflict.value) return t("invoices.editor.conflict.title");
  return saveState.value === "error" ? saveError.value : "";
});
/** Se puede escribir y hay algo escrito sin guardar. */
const pendingText = () => !conflict.value && !store.readOnly && dirty();

const guard = useLeaveGuard({
  sheet,
  settled: () => !pendingText() || save(),
  unsaved: pendingText,
});
const { issue, customerSheet, missingItems, confirmIssue, checkAgain, completeParty } =
  useIssueFlow({
    invoice: () => inv.value,
    onConflict: () => (conflict.value = true),
    onIssued: guard.release,
    refresh: () => emit("refresh"),
  });

// El guardado en curso. Salir del campo y «Revisar y emitir» guardan a la vez: el segundo espera al
// primero, para no mandar dos veces la misma `lock_version` (R8-F-02).
let inflight: Promise<boolean> | null = null;

/** Guarda el motivo y la descripción si han cambiado. Devuelve si quedó todo guardado. */
async function save(): Promise<boolean> {
  while (inflight) await inflight;
  inflight = persist().finally(() => {
    inflight = null;
  });
  return inflight;
}

async function persist(): Promise<boolean> {
  if (conflict.value || store.readOnly) return false;
  if (!reason.value.trim()) {
    reasonError.value = t("invoices.corrective.reasonError");
    return false;
  }
  reasonError.value = "";
  // Lo que dijera un guardado anterior ya no vale: puede haber fallado mientras este esperaba.
  actionError.value = "";
  if (!dirty()) {
    saveState.value = "saved";
    return true;
  }
  saveState.value = "saving";
  const r = store.observe(
    await saveCorrectiveDraft(inv.value.id, {
      lock_version: inv.value.lock_version,
      reason: reason.value.trim(),
      description: description.value.trim() || null,
    }),
  );
  uncertain.value = !r.ok && (r.offline === true || r.status >= 500);
  if (r.ok) {
    current.value = r.data;
    saveState.value = "saved";
    return true;
  }
  if (r.type === PROBLEM.invoiceModified || r.type === PROBLEM.invoiceIssuedImmutable) {
    conflict.value = true;
  } else {
    actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    saveError.value = r.offline
      ? actionError.value
      : `${t("quotes.editor.save.error")} ${actionError.value}`;
  }
  saveState.value = "error";
  return false;
}

/** «Guardar», y lo primero de «Revisar y emitir»: sin motivo, el foco va a él. */
async function saveNow(): Promise<boolean> {
  actionError.value = "";
  const saved = await save();
  if (!saved) {
    await nextTick();
    if (reasonError.value) reasonEl.value?.focus();
  }
  return saved;
}

async function review() {
  if (await saveNow()) await issue.review();
}

async function complete(key: string) {
  if (!(await completeParty(key))) reasonEl.value?.focus();
}

async function onCustomerSaved() {
  customerSheet.value = null;
  if (issue.phase.value === "missing") await issue.review();
}

/** Borra el borrador y vuelve a «Corregir la factura» de la primera que rectifica. */
async function restart() {
  if (busy.value) return;
  busy.value = true;
  const r = store.observe(await deleteInvoiceDraft(inv.value.id, inv.value.lock_version));
  busy.value = false;
  sheet.value = null;
  if (!r.ok) {
    if (r.type === PROBLEM.invoiceModified) conflict.value = true;
    else actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  const first = rectified.value[0];
  guard.release();
  await router.push(
    first ? { name: "invoice-correct", params: { id: first.invoice_id } } : { name: "invoices" },
  );
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-0 lg:pb-6">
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
          @select="sheet = 'restart'"
        />
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="font-display text-2xl text-text">{{ t("invoices.corrective.title") }}</h1>
        <BaseBadge tone="draft" icon="pencil">{{ t("invoices.chip.draft") }}</BaseBadge>
      </div>
      <p class="text-sm text-muted">{{ t("invoices.noNumber") }}</p>
      <p class="break-words font-semibold text-text">{{ inv.customer.name }}</p>
      <p v-if="rectified.length" class="text-sm text-text">
        {{ t("invoices.corrective.rectifies") }}
        <template v-for="(r, i) in rectified" :key="r.invoice_id">
          <template v-if="i > 0">, </template>
          <RouterLink
            :to="{ name: 'invoice', params: { id: r.invoice_id } }"
            class="focus-ring inline-flex min-h-11 items-center font-semibold underline"
          >
            {{ r.number }}
          </RouterLink>
        </template>
      </p>
      <p class="text-sm text-muted" role="status" data-testid="save-status">
        {{
          saveState === "saving"
            ? t("quotes.editor.save.saving")
            : saveState === "error"
              ? t("quotes.editor.save.error")
              : dirty()
                ? t("quotes.editor.save.unsaved")
                : t("quotes.editor.save.saved")
        }}
      </p>
    </header>

    <BaseAlert
      v-if="conflict"
      tone="danger"
      :title="t('invoices.editor.conflict.title')"
      data-testid="conflict"
    >
      {{ t("invoices.editor.conflict.body") }}
      <template #actions>
        <BaseButton @click="emit('refresh')">{{ t("invoices.editor.conflict.reload") }}</BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-if="actionError" tone="danger" :title="actionError" />
    <BaseAlert
      v-if="issue.error.value && issue.phase.value !== 'sheet'"
      tone="danger"
      :title="issue.error.value"
    />
    <IssueAlerts :phase="issue.phase.value" @check="checkAgain" />
    <MissingDataPanel
      :title="t('invoices.missing.title')"
      :note="t('invoices.missing.none')"
      :complete-label="t('invoices.missing.complete')"
      :items="missingItems"
      @complete="complete"
    />

    <div class="flex flex-col gap-1">
      <label :for="`${uid}-reason`" class="text-sm font-medium text-text">
        {{ t("invoices.corrective.reason") }}
      </label>
      <textarea
        :id="`${uid}-reason`"
        ref="reasonEl"
        v-model="reason"
        rows="3"
        maxlength="500"
        required
        :readonly="conflict || store.readOnly"
        :aria-invalid="reasonError ? 'true' : undefined"
        :aria-describedby="reasonError ? `${uid}-reason-error` : `${uid}-reason-help`"
        class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text read-only:bg-surface-alt"
        data-testid="corrective-reason"
        @focusout="save"
      />
      <p v-if="reasonError" :id="`${uid}-reason-error`" class="text-sm font-semibold text-danger">
        {{ reasonError }}
      </p>
      <p v-else :id="`${uid}-reason-help`" class="text-sm text-muted">
        {{ t("invoices.corrective.reasonHelp") }}
      </p>
    </div>
    <div class="flex flex-col gap-1">
      <label :for="`${uid}-desc`" class="text-sm font-medium text-text">
        {{ t("invoices.editor.description") }}
      </label>
      <textarea
        :id="`${uid}-desc`"
        v-model="description"
        rows="3"
        maxlength="500"
        :readonly="conflict || store.readOnly"
        class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text read-only:bg-surface-alt"
        @focusout="save"
      />
    </div>

    <section class="flex flex-col gap-3" :aria-labelledby="`${uid}-lines`">
      <h2 :id="`${uid}-lines`" class="font-display text-xl text-text">
        {{ t("invoices.editor.lines.title") }}
      </h2>
      <p class="text-sm text-muted">{{ t("invoices.corrective.linesHelp") }}</p>
      <AmountTable :rows="rows" :caption="t('invoices.editor.lines.title')" />
      <InvoiceTotals :invoice="inv" />
    </section>

    <IssueBar
      :invoice-id="inv.id"
      :phase="issue.phase.value"
      :blocked="conflict"
      @review="review"
      @demo="sheet = 'demo'"
    >
      <template v-if="!store.readOnly" #save>
        <SaveDraftButton
          :save="saveNow"
          :unsaved="dirty()"
          :problem="problem"
          :disabled="conflict || issue.maybeIssued.value"
        />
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
      v-if="sheet === 'restart'"
      write
      danger
      :title="t('invoices.corrective.restartTitle')"
      :body="t('invoices.corrective.restartBody')"
      :confirm-label="t('invoices.corrective.restartConfirm')"
      :cancel-label="t('invoices.editor.delete.cancel')"
      :loading="busy"
      @confirm="restart"
      @cancel="sheet = null"
    />
    <LeaveSheet v-if="sheet === 'leave'" @answer="guard.answer" />
    <DemoEnterSheet v-if="sheet === 'demo'" @close="sheet = null" />
    <CustomerSheet
      v-if="customerSheet"
      :customer-id="inv.customer.id"
      :focus="customerSheet.focus"
      @saved="onCustomerSaved"
      @cancel="customerSheet = null"
    />
  </main>
</template>
