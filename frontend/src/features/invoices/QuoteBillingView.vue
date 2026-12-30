<script setup lang="ts">
// Facturar un presupuesto (/presupuestos/:id/facturar, docs/08 §8.3): resumen de la obra, sus
// facturas y borradores, y qué facturar ahora. Las cuatro opciones se ven siempre; la que no se
// puede preparar va deshabilitada con su motivo, que llega como código (CA-FA-27). El anticipo
// pide solo lo cobrado (CA-FA-28) y la certificación enseña por línea lo presupuestado, lo
// certificado y lo que queda (CA-FA-29). Con dos tipos de IVA se avisa antes de crear (CA-FA-32).
// Los importes los da el servidor: aquí no se calcula ninguno (RN-02).
import { computed, nextTick, reactive, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { isBlank, MONEY, parseDecimal, QUANTITY, toInput } from "@/lib/decimal";
import { formatDate, formatMoney, formatQuantity } from "@/lib/format";
import { useTypedWork } from "@/lib/unsavedWork";
import { useQuotesStore } from "@/stores/quotes";
import {
  getQuoteBilling,
  invoiceQuote,
  type BillingPhase,
  type QuoteBilling,
  type QuoteInvoiceBody,
} from "./api";
import InvoiceStateAlerts from "./InvoiceStateAlerts.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import type { LoadState } from "./useLoadInvoice";

type Phase = BillingPhase["phase"];

const { t } = useI18n();
useTypedWork();
const route = useRoute();
const router = useRouter();
const store = useQuotesStore();
const uid = useId();

const quoteId = computed(() => String(route.params.id));
const billing = ref<QuoteBilling | null>(null);
const state = ref<LoadState>("loading");
const chosen = ref<Phase | null>(null);
const gross = ref("");
const done = reactive<Record<string, string>>({});
const attempted = ref(false);
const busy = ref(false);
const failure = ref("");
const failureEl = ref<HTMLElement | null>(null);
const splitSheet = ref(false);

async function load() {
  state.value = "loading";
  const r = store.observe(await getQuoteBilling(quoteId.value));
  if (!r.ok) {
    state.value = r.offline ? "offline" : r.status === 404 ? "notFound" : "error";
    return;
  }
  billing.value = r.data;
  for (const l of r.data.lines) done[l.quote_line_id] ??= "";
  state.value = "ready";
  const current = r.data.phases.find((p) => p.phase === chosen.value);
  if (!current?.available) chosen.value = null;
}
watch(quoteId, () => void load(), { immediate: true });

const b = computed(() => billing.value);
const invoiced = computed(() => b.value?.status === "invoiced");
const option = computed(() => b.value?.phases.find((p) => p.phase === chosen.value) ?? null);
const canPrepare = computed(() => !store.readOnly && !invoiced.value);
const hasExtraVat = computed(() => Number(b.value?.extra_vat ?? "0") > 0);

const summaryRows = computed(() => {
  if (!b.value) return [];
  return [
    { key: "quoted", label: t("invoices.billing.quoted"), value: b.value.quoted },
    { key: "invoiced", label: t("invoices.billing.invoiced"), value: b.value.invoiced },
    { key: "pending", label: t("invoices.billing.pending"), value: b.value.pending },
    { key: "difference", label: t("invoices.billing.difference"), value: b.value.difference },
  ];
});

function invoiceLabel(i: QuoteBilling["invoices"][number]): string {
  if (i.kind === "corrective") return t("invoices.chip.corrective");
  return i.phase ? t(`invoices.phase.${i.phase}`) : t("invoices.phase.full");
}

// --- Lo que pide cada fase --------------------------------------------------------------

const grossError = computed(() => {
  if (!attempted.value || chosen.value !== "advance") return "";
  const amount = parseDecimal(gross.value, MONEY);
  return amount === null || gross.value.trim().startsWith("-") || !(Number(amount) > 0)
    ? t("invoices.billing.advance.error")
    : "";
});

function doneError(lineId: string): string {
  const text = done[lineId] ?? "";
  if (!attempted.value || isBlank(text)) return "";
  const q = parseDecimal(text, QUANTITY);
  return q === null || text.trim().startsWith("-") || !(Number(q) > 0)
    ? t("invoices.billing.progress.lineError")
    : "";
}

const doneLines = computed(() =>
  (b.value?.lines ?? [])
    .filter((l) => !isBlank(done[l.quote_line_id] ?? ""))
    .map((l) => ({
      quote_line_id: l.quote_line_id,
      quantity: parseDecimal(done[l.quote_line_id]!, QUANTITY) ?? "",
    })),
);
const progressError = computed(() => {
  if (!attempted.value || chosen.value !== "progress") return "";
  if (b.value?.lines.some((l) => doneError(l.quote_line_id))) return "";
  return doneLines.value.length ? "" : t("invoices.billing.progress.empty");
});

function allRemaining(lineId: string, remaining: string) {
  done[lineId] = toInput(remaining);
}

function body(): QuoteInvoiceBody | null {
  switch (chosen.value) {
    case "full":
      return { phase: "full", reverse_charge: false };
    case "final":
      return { phase: "final", reverse_charge: false };
    case "advance": {
      const amount = parseDecimal(gross.value, MONEY);
      return grossError.value || amount === null
        ? null
        : { phase: "advance", reverse_charge: false, gross_amount: amount };
    }
    case "progress": {
      const invalid = b.value?.lines.some((l) => doneError(l.quote_line_id));
      return invalid || progressError.value || !doneLines.value.length
        ? null
        : { phase: "progress", reverse_charge: false, lines: doneLines.value };
    }
    default:
      return null;
  }
}

// --- Crear el borrador ---------------------------------------------------------------------

async function prepare() {
  failure.value = "";
  attempted.value = true;
  await nextTick();
  if (!body()) {
    document.querySelector<HTMLElement>(`#${CSS.escape(uid)}-form [aria-invalid="true"]`)?.focus();
    return;
  }
  if (option.value?.separate_outside) {
    splitSheet.value = true;
    return;
  }
  await create();
}

async function create() {
  const payload = body();
  if (!payload || busy.value) return;
  busy.value = true;
  const r = await invoiceQuote(quoteId.value, payload);
  busy.value = false;
  splitSheet.value = false;
  if (r.ok) {
    const first = r.data.items[0];
    if (first) await router.push({ name: "invoice", params: { id: first.id } });
    return;
  }
  store.observe(r);
  if (r.type === PROBLEM.phaseUnavailable && r.reason) {
    failure.value = t(`invoices.billing.reason.${r.reason}`);
    await load();
  } else {
    failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  }
  await nextTick();
  failureEl.value?.focus();
}
</script>

<template>
  <InvoiceStateAlerts
    v-if="state !== 'ready' || !b"
    :state="state === 'ready' ? 'loading' : state"
    :title="t('invoices.stateTitle.billing')"
    @retry="load"
  />
  <main v-else id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="{ name: 'quote', params: { id: b.quote_id } }"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ t("invoices.billing.back", { number: b.number }) }}
      </RouterLink>
      <h1 class="font-display text-2xl text-text">
        {{ t("invoices.billing.title", { number: b.number }) }}
      </h1>
    </header>

    <section
      class="flex flex-col gap-2 rounded-md border border-border-strong p-4"
      :aria-labelledby="`${uid}-summary`"
      data-testid="billing-summary"
    >
      <h2 :id="`${uid}-summary`" class="font-sans text-base font-semibold text-text">
        {{ t("invoices.billing.summary") }}
      </h2>
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
        <template v-for="row in summaryRows" :key="row.key">
          <dt class="text-muted">{{ row.label }}</dt>
          <dd class="text-right font-semibold text-text" :data-row="row.key">
            <SignedAmount :value="row.value" />
          </dd>
        </template>
      </dl>
      <p class="text-sm text-muted">{{ t("invoices.billing.withoutVat") }}</p>
    </section>

    <BaseAlert
      v-if="hasExtraVat"
      tone="warning"
      :title="t('invoices.warning.extra_vat_due', { amount: formatMoney(b.extra_vat) })"
    />
    <BaseAlert v-if="invoiced" tone="success" :title="t('invoices.billing.closed')" />

    <section class="flex flex-col gap-2" :aria-labelledby="`${uid}-invoices`">
      <h2 :id="`${uid}-invoices`" class="font-display text-xl text-text">
        {{ t("invoices.billing.invoices") }}
      </h2>
      <p v-if="!b.invoices.length" class="text-muted">{{ t("invoices.billing.noInvoices") }}</p>
      <ul v-else class="flex flex-col gap-2" data-testid="billing-invoices">
        <li
          v-for="i in b.invoices"
          :key="i.id"
          class="flex items-center justify-between gap-3 rounded-md p-3"
          :class="
            i.status === 'draft'
              ? 'border-2 border-dashed border-border-strong'
              : 'border border-issued bg-issued-bg'
          "
        >
          <RouterLink
            :to="{ name: 'invoice', params: { id: i.id } }"
            class="focus-ring flex min-h-11 min-w-0 flex-col justify-center font-semibold text-text underline"
          >
            <span>{{ invoiceLabel(i) }} · {{ i.number ?? t("invoices.chip.draft") }}</span>
            <span v-if="i.issue_date" class="text-sm font-normal text-muted no-underline">
              {{ t("invoices.detail.issuedOn", { date: formatDate(i.issue_date) }) }}
            </span>
          </RouterLink>
          <span class="shrink-0 text-right text-text">
            <SignedAmount :value="i.base" />
            <span class="block text-sm text-muted">{{ t("invoices.billing.base") }}</span>
          </span>
        </li>
      </ul>
    </section>

    <section v-if="canPrepare" class="flex flex-col gap-3" :aria-labelledby="`${uid}-next`">
      <h2 :id="`${uid}-next`" class="font-display text-xl text-text">
        {{ t("invoices.billing.next") }}
      </h2>
      <div v-if="failure" ref="failureEl" tabindex="-1" class="outline-none">
        <BaseAlert tone="danger" :title="failure" />
      </div>
      <fieldset class="flex flex-col gap-1" data-testid="billing-phases">
        <legend class="sr-only">{{ t("invoices.billing.next") }}</legend>
        <div v-for="p in b.phases" :key="p.phase" class="flex flex-col py-1">
          <label
            class="flex min-h-11 items-start gap-3 text-text"
            :class="p.available ? 'cursor-pointer' : 'text-muted'"
          >
            <input
              v-model="chosen"
              type="radio"
              :name="`${uid}-phase`"
              :value="p.phase"
              :disabled="!p.available"
              :aria-describedby="`${uid}-${p.phase}-help`"
              class="focus-ring mt-1 h-5 w-5 shrink-0"
              :data-phase="p.phase"
              @change="
                attempted = false;
                failure = '';
              "
            />
            <span class="flex flex-col">
              <span class="font-semibold">{{ t(`invoices.billing.option.${p.phase}`) }}</span>
              <span :id="`${uid}-${p.phase}-help`" class="text-sm">
                <template v-if="p.available">{{ t(`invoices.billing.help.${p.phase}`) }}</template>
                <template v-else-if="p.reason">
                  {{ t(`invoices.billing.reason.${p.reason}`) }}
                </template>
              </span>
            </span>
          </label>
        </div>
      </fieldset>

      <div v-if="option" :id="`${uid}-form`" class="flex flex-col gap-3">
        <BaseField
          v-if="chosen === 'advance'"
          v-model="gross"
          :label="t('invoices.billing.advance.label')"
          :hint="t('invoices.billing.advance.help')"
          inputmode="decimal"
          autocomplete="off"
          :error="grossError"
          data-testid="advance-amount"
        />

        <template v-else-if="chosen === 'progress'">
          <p class="text-text">{{ t("invoices.billing.progress.intro") }}</p>
          <p v-if="progressError" class="font-semibold text-danger" role="alert">
            {{ progressError }}
          </p>
          <ul class="flex flex-col gap-2" data-testid="progress-lines">
            <li
              v-for="l in b.lines"
              :key="l.quote_line_id"
              class="flex flex-col gap-2 rounded-md border border-border-strong p-3"
            >
              <h3 class="break-words font-sans text-base font-semibold text-text">
                {{ l.description }}
              </h3>
              <dl class="grid grid-cols-3 gap-2 text-sm">
                <div>
                  <dt class="text-muted">{{ t("invoices.billing.progress.quoted") }}</dt>
                  <dd class="num text-text">{{ formatQuantity(l.quantity) }} {{ l.unit }}</dd>
                </div>
                <div>
                  <dt class="text-muted">{{ t("invoices.billing.progress.certified") }}</dt>
                  <dd class="num text-text">{{ formatQuantity(l.certified) }} {{ l.unit }}</dd>
                </div>
                <div>
                  <dt class="text-muted">{{ t("invoices.billing.progress.remaining") }}</dt>
                  <dd class="num text-text">{{ formatQuantity(l.remaining) }} {{ l.unit }}</dd>
                </div>
              </dl>
              <div class="flex flex-wrap items-end gap-2">
                <div class="min-w-0 flex-1">
                  <BaseField
                    v-model="done[l.quote_line_id]"
                    :label="t('invoices.billing.progress.done', { concept: l.description })"
                    inputmode="decimal"
                    autocomplete="off"
                    :error="doneError(l.quote_line_id)"
                  />
                </div>
                <BaseButton
                  v-if="Number(l.remaining) > 0"
                  variant="secondary"
                  :aria-label="t('invoices.billing.progress.allLabel', { concept: l.description })"
                  @click="allRemaining(l.quote_line_id, l.remaining)"
                >
                  {{ t("invoices.billing.progress.all") }}
                </BaseButton>
              </div>
            </li>
          </ul>
          <p class="text-sm text-muted">{{ t("invoices.billing.progress.additional") }}</p>
        </template>

        <p v-else-if="chosen === 'final'" class="text-text">
          {{ t("invoices.billing.final.intro") }}
        </p>

        <p v-if="option.separate_outside" class="text-sm text-text" data-testid="split-note">
          {{ t("invoices.billing.split") }}
        </p>
        <div>
          <BaseButton write size="lg" :loading="busy" data-testid="prepare" @click="prepare">
            {{ t("invoices.billing.prepare") }}
          </BaseButton>
        </div>
      </div>
    </section>

    <ConfirmSheet
      v-if="splitSheet"
      write
      :title="t('invoices.billing.splitTitle')"
      :body="t('invoices.billing.split')"
      :confirm-label="t('invoices.billing.splitConfirm')"
      :cancel-label="t('invoices.billing.splitCancel')"
      :loading="busy"
      @confirm="create"
      @cancel="splitSheet = false"
    />
  </main>
</template>
