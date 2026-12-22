<script setup lang="ts">
// Borrador de una rectificativa (docs/08 §10.2, paso 3). En solo lectura salvo el motivo, que es
// obligatorio y ya viene escrito, y la descripción (E4). Para cambiar las cantidades, «Empezar de
// nuevo», que borra el borrador. Se emite con la misma hoja que el resto, que dice además qué
// pasará con el dinero (`balance_after`).
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteLeave, RouterLink, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MissingDataPanel from "@/components/base/MissingDataPanel.vue";
import MoreMenu from "@/components/base/MoreMenu.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import CustomerSheet, { type CustomerField } from "@/features/customers/CustomerSheet.vue";
import DemoEnterSheet from "@/features/demo/DemoEnterSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import { deleteInvoiceDraft, saveCorrectiveDraft, type Invoice } from "./api";
import InvoiceTotals from "./InvoiceTotals.vue";
import IssueSheet from "./IssueSheet.vue";
import { useIssue } from "./useIssue";

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ refresh: [] }>();

const { t } = useI18n();
const router = useRouter();
const store = useQuotesStore();
const session = useSessionStore();
const uid = useId();

const current = ref<Invoice>(props.invoice);
const inv = computed(() => current.value);
const issue = useIssue(() => current.value.id);
const reason = ref(props.invoice.correction?.reason ?? "");
const description = ref(props.invoice.description ?? "");
const saveState = ref<"saved" | "saving" | "error">("saved");
const conflict = ref(false);
const actionError = ref("");
const busy = ref(false);
const sheet = ref<"restart" | "demo" | "leave" | null>(null);
const customerSheet = ref<{ focus?: CustomerField } | null>(null);
const reasonError = ref("");
const reasonEl = ref<HTMLTextAreaElement | null>(null);

const canIssue = computed(() => session.user?.can_issue === true);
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
const backHere = computed(
  () => router.resolve({ name: "invoice", params: { id: inv.value.id } }).fullPath,
);
const missingItems = computed(() =>
  (issue.phase.value === "missing" ? (issue.summary.value?.missing ?? []) : []).map((key) => ({
    key,
    label: t(`invoices.missing.${key}`),
  })),
);

const dirty = () =>
  reason.value.trim() !== (inv.value.correction?.reason ?? "") ||
  (description.value.trim() || null) !== inv.value.description;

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
  if (!dirty()) return true;
  saveState.value = "saving";
  const r = store.observe(
    await saveCorrectiveDraft(inv.value.id, {
      lock_version: inv.value.lock_version,
      reason: reason.value.trim(),
      description: description.value.trim() || null,
    }),
  );
  if (r.ok) {
    current.value = r.data;
    saveState.value = "saved";
    return true;
  }
  if (r.type === PROBLEM.invoiceModified || r.type === PROBLEM.invoiceIssuedImmutable) {
    conflict.value = true;
  } else {
    actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  }
  saveState.value = "error";
  return false;
}

async function review() {
  actionError.value = "";
  if (!(await save())) {
    await nextTick();
    if (reasonError.value) reasonEl.value?.focus();
    return;
  }
  await issue.review();
}

async function confirmIssue() {
  const outcome = await issue.confirm();
  if (!outcome) return;
  if ("conflict" in outcome) {
    conflict.value = true;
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
    default:
      reasonEl.value?.focus();
  }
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
  leaving = true;
  await router.push(
    first ? { name: "invoice-correct", params: { id: first.invoice_id } } : { name: "invoices" },
  );
}

// --- Salir con cambios sin guardar (R8-F-09) ---------------------------------------------------

// Ya emitida o borrada: no queda nada que guardar.
let leaving = false;
let leaveResolve: ((leave: boolean) => void) | null = null;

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
  if (leaving || conflict.value || store.readOnly || !dirty()) return true;
  return (await save()) || askLeave();
}
onBeforeRouteLeave(canLeave);

function onBeforeUnload(event: BeforeUnloadEvent) {
  if (!leaving && !conflict.value && !store.readOnly && dirty()) event.preventDefault();
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-40 lg:pb-6">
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
    <BaseAlert
      v-if="issue.phase.value === 'checking'"
      tone="info"
      :title="t('invoices.issue.checking')"
    />
    <BaseAlert
      v-if="issue.phase.value === 'unknown'"
      tone="warning"
      :title="t('invoices.issue.checkFailed')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="checkAgain">
          {{ t("invoices.issue.checkAgain") }}
        </BaseButton>
      </template>
    </BaseAlert>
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

    <StickyBar :label="t('invoices.editor.previewBar')" class="lg:mt-6">
      <div class="flex w-full flex-col gap-2">
        <div class="flex flex-wrap justify-end gap-2">
          <LinkButton :to="{ name: 'invoice-pdf', params: { id: inv.id } }" variant="secondary">
            {{ t("invoices.editor.preview") }}
          </LinkButton>
          <BaseButton
            v-if="canIssue && !store.readOnly"
            size="lg"
            :loading="issue.phase.value === 'loading'"
            :disabled="
              conflict || issue.phase.value === 'checking' || issue.phase.value === 'unknown'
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
          >
            {{ t("invoices.issue.title") }}
          </BaseButton>
        </div>
        <p
          v-if="!canIssue && !store.readOnly"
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
      v-if="sheet === 'restart'"
      danger
      :title="t('invoices.corrective.restartTitle')"
      :body="t('invoices.corrective.restartBody')"
      :confirm-label="t('invoices.corrective.restartConfirm')"
      :cancel-label="t('invoices.editor.delete.cancel')"
      :loading="busy"
      @confirm="restart"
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
    <CustomerSheet
      v-if="customerSheet"
      :customer-id="inv.customer.id"
      :focus="customerSheet.focus"
      @saved="onCustomerSaved"
      @cancel="customerSheet = null"
    />
  </main>
</template>
