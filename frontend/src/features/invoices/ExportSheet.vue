<script setup lang="ts">
// Hoja «Exportar el libro de facturas» (docs/08 §11.2, RF-FA-09, D10, CA-FA-44). Periodo y
// formato; antes de descargar enseña cuántas facturas entran y lo que suman, que da el servidor.
// Sin fechas, el servidor toma el trimestre en curso en España. Se exporta también sin
// suscripción (RN-12).
import { computed, reactive, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LoadState from "@/components/base/LoadState.vue";
import { download } from "@/features/quotes/usePdfDelivery";
import { formatDate, formatMoney } from "@/lib/format";
import {
  previousQuarter,
  quarterOf,
  quarterRange,
  spainToday,
  type Quarter,
} from "@/lib/spainDate";
import { useQuotesStore } from "@/stores/quotes";
import {
  downloadExport,
  getExportSummary,
  type ExportFormat,
  type ExportPeriod,
  type ExportSummary,
} from "./api";

type PeriodKind = "current" | "previous" | "quarter" | "range";
const PERIODS: PeriodKind[] = ["current", "previous", "quarter", "range"];
const FORMATS: ExportFormat[] = ["xlsx", "csv"];
const QUARTERS = [1, 2, 3, 4] as const;
const SUMMARY_DELAY_MS = 300;

const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();
const uid = useId();

const now = quarterOf(spainToday());
const years = Array.from({ length: 6 }, (_, i) => now.year - i);
const form = reactive({
  kind: "current" as PeriodKind,
  year: now.year,
  quarter: now.quarter as Quarter["quarter"],
  start: "",
  end: "",
  format: "xlsx" as ExportFormat,
});
const summary = ref<ExportSummary | null>(null);
// `idle`: «Entre dos fechas» sin las dos fechas en orden.
const state = ref<"idle" | "loading" | "ready" | "error">("loading");
const failure = ref("");
/** El resumen no ha llegado, y pedirlo otra vez puede servir. */
const retriable = ref(false);
/** No ha llegado por falta de red: al volver, se pide solo (docs/11 §13.1). */
const offline = ref(false);
const done = ref("");
const busy = ref(false);
let seq = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

/** El periodo pedido; `null` si las fechas a mano aún no están completas o están al revés. */
const period = computed<ExportPeriod | null>(() => {
  switch (form.kind) {
    case "current":
      return {};
    case "previous":
      return quarterRange(previousQuarter(now));
    case "quarter":
      return quarterRange({ year: form.year, quarter: form.quarter });
    default:
      return form.start && form.end && form.start <= form.end
        ? { start: form.start, end: form.end }
        : null;
  }
});

function retrySummary() {
  if (!period.value) return;
  failure.value = "";
  state.value = "loading";
  void loadSummary(period.value);
}

async function loadSummary(wanted: ExportPeriod) {
  const mine = ++seq;
  const r = quotes.observe(await getExportSummary(wanted));
  if (mine !== seq) return;
  if (r.ok) {
    summary.value = r.data;
    state.value = "ready";
    return;
  }
  summary.value = null;
  state.value = "error";
  offline.value = !!r.offline;
  retriable.value = r.type !== PROBLEM.tooManyDocuments && r.type !== PROBLEM.periodInvalid;
  failure.value =
    r.type === PROBLEM.tooManyDocuments
      ? t("invoices.export.tooMany")
      : r.type === PROBLEM.periodInvalid
        ? t("invoices.export.periodInvalid")
        : t("invoices.export.error");
}

watch(
  period,
  (wanted) => {
    clearTimeout(timer);
    seq++;
    done.value = "";
    failure.value = "";
    summary.value = null;
    if (wanted === null) {
      state.value = "idle";
      return;
    }
    state.value = "loading";
    timer = setTimeout(() => void loadSummary(wanted), SUMMARY_DELAY_MS);
  },
  { immediate: true, deep: true },
);

// Hay alguna fecha escrita, pero no las dos en orden.
const rangeInvalid = computed(() => period.value === null && Boolean(form.start || form.end));

const countText = computed(() => {
  const s = summary.value;
  if (!s) return "";
  return t(
    "invoices.export.count",
    { count: s.count, start: formatDate(s.start), end: formatDate(s.end) },
    s.count,
  );
});
const canDownload = computed(() => state.value === "ready" && (summary.value?.count ?? 0) > 0);

async function save() {
  const wanted = period.value;
  if (!canDownload.value || wanted === null || busy.value) return;
  busy.value = true;
  done.value = "";
  failure.value = "";
  const r = quotes.observe(await downloadExport(wanted, form.format));
  busy.value = false;
  if (r.ok) {
    download(r.data.blob, r.data.filename);
    done.value = t("invoices.export.done", { filename: r.data.filename });
    return;
  }
  failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
}
</script>

<template>
  <ConfirmSheet
    :title="t('invoices.export.title')"
    :confirm-label="t('invoices.export.download')"
    :cancel-label="t('invoices.export.cancel')"
    :confirm-disabled="!canDownload"
    :disabled-reason="state === 'ready' ? countText : undefined"
    :loading="busy"
    @confirm="save"
    @cancel="emit('close')"
  >
    <div class="flex flex-col gap-3">
      <p class="text-sm text-text">{{ t("invoices.export.hint") }}</p>
      <fieldset class="flex flex-col gap-1">
        <legend class="text-sm font-medium text-text">{{ t("invoices.export.period") }}</legend>
        <label
          v-for="p in PERIODS"
          :key="p"
          class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
        >
          <input
            v-model="form.kind"
            type="radio"
            :name="`${uid}-period`"
            :value="p"
            class="focus-ring h-5 w-5 shrink-0"
          />
          {{ t(`invoices.export.${p}`) }}
        </label>
      </fieldset>
      <div v-if="form.kind === 'quarter'" class="grid grid-cols-2 gap-2">
        <div class="flex flex-col gap-1">
          <label :for="`${uid}-year`" class="text-sm font-medium text-text">
            {{ t("invoices.export.year") }}
          </label>
          <select
            :id="`${uid}-year`"
            v-model.number="form.year"
            class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
          >
            <option v-for="y in years" :key="y" :value="y">{{ y }}</option>
          </select>
        </div>
        <div class="flex flex-col gap-1">
          <label :for="`${uid}-quarter`" class="text-sm font-medium text-text">
            {{ t("invoices.export.quarterLabel") }}
          </label>
          <select
            :id="`${uid}-quarter`"
            v-model.number="form.quarter"
            class="focus-ring min-h-11 w-full rounded-md border-2 border-border-strong bg-surface px-3 font-sans text-base text-text"
          >
            <option v-for="q in QUARTERS" :key="q" :value="q">
              {{ t("invoices.export.quarterN", { n: q }) }}
            </option>
          </select>
        </div>
      </div>
      <div v-if="form.kind === 'range'" class="grid grid-cols-2 gap-2">
        <BaseField v-model="form.start" type="date" :label="t('invoices.export.start')" />
        <BaseField v-model="form.end" type="date" :label="t('invoices.export.end')" />
      </div>
      <fieldset class="flex flex-col gap-1">
        <legend class="text-sm font-medium text-text">{{ t("invoices.export.format") }}</legend>
        <label
          v-for="f in FORMATS"
          :key="f"
          class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
        >
          <input
            v-model="form.format"
            type="radio"
            :name="`${uid}-format`"
            :value="f"
            class="focus-ring h-5 w-5 shrink-0"
          />
          {{ t(`invoices.export.${f}`) }}
        </label>
      </fieldset>
      <div
        role="status"
        aria-live="polite"
        class="flex flex-col gap-1"
        data-testid="export-summary"
      >
        <p v-if="state === 'loading'" class="text-muted">{{ t("invoices.export.loading") }}</p>
        <p v-else-if="rangeInvalid" class="text-text">
          {{ t("invoices.export.periodInvalid") }}
        </p>
        <template v-else-if="summary">
          <p class="font-semibold text-text">{{ countText }}</p>
          <p v-if="summary.count" class="num text-sm text-text">
            {{
              t("invoices.export.totals", {
                base: formatMoney(summary.base),
                tax: formatMoney(summary.tax),
                total: formatMoney(summary.total),
              })
            }}
          </p>
          <p v-if="summary.demo" class="text-sm text-text">{{ t("invoices.export.demo") }}</p>
        </template>
        <p v-if="done" class="text-sm text-text">{{ done }}</p>
      </div>
      <LoadState
        v-if="state === 'error' && offline"
        state="offline"
        :loading="t('invoices.export.loading')"
        :error="t('invoices.export.error')"
        @retry="retrySummary"
      />
      <BaseAlert v-else-if="failure" tone="danger" :title="failure">
        <template v-if="state === 'error' && retriable" #actions>
          <BaseButton variant="secondary" @click="retrySummary">{{ t("common.retry") }}</BaseButton>
        </template>
      </BaseAlert>
    </div>
  </ConfirmSheet>
</template>
