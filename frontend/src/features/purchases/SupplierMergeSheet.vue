<script setup lang="ts">
// Hoja «Fusionar con otro» (docs/11 §6.3): se busca el otro, se elige con cuál se queda, con los
// datos de los dos a la vista, y dice cuántas compras se mueven. No se puede deshacer.
import { computed, onBeforeUnmount, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiFailure } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import {
  getSupplier,
  mergeSuppliers,
  searchSuppliers,
  type Supplier,
  type SupplierDetail,
} from "./api";

const SEARCH_DELAY_MS = 250;

const props = defineProps<{ supplier: SupplierDetail }>();
const emit = defineEmits<{ merged: [kept: SupplierDetail]; cancel: []; stale: [] }>();
const { t } = useI18n();
const store = useQuotesStore();
const uid = useId();

/** Los dos, leídos al elegir el otro: se confirma sobre lo que se enseña. */
const mine = ref<SupplierDetail>(props.supplier);
const other = ref<SupplierDetail | null>(null);
const keepId = ref(props.supplier.id);
const text = ref("");
const results = ref<Supplier[]>([]);
const picking = ref(false);
const merging = ref(false);
const failure = ref("");
const searchFailure = ref("");
/** La búsqueda a la que corresponden los resultados; sin ninguna todavía, `null`. */
const searched = ref<string | null>(null);
/** La ficha de detrás ya no es la que hay: al volver se carga otra vez. */
let stale = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let searchSeq = 0;
let pickSeq = 0;
/** Lo que se lee en el campo del elegido. Con otro texto, aunque sea el de otra opción, no vale. */
const pickedLabel = ref<string | null>(null);

const options = computed<ComboOption[]>(() =>
  results.value
    .filter((s) => s.id !== props.supplier.id)
    .map((s) => ({ id: s.id, label: s.name, ...(s.tax_id ? { hint: s.tax_id } : {}) })),
);
const noneFound = computed(() => {
  if (searched.value === null || options.value.length > 0 || pickedLabel.value !== null) return "";
  return searched.value
    ? t("suppliers.emptySearch", { query: searched.value })
    : t("suppliers.merge.alone");
});
const both = computed(() => (other.value ? [mine.value, other.value] : []));
const kept = computed(() => both.value.find((s) => s.id === keepId.value) ?? null);
const absorbed = computed(() => both.value.find((s) => s.id !== keepId.value) ?? null);
const differentTaxId = computed(
  () =>
    !!kept.value?.tax_id && !!absorbed.value?.tax_id && kept.value.tax_id !== absorbed.value.tax_id,
);
/** El que se queda solo toma lo que no tiene, y lo decide el servidor: aquí se avisa. */
const fills = computed(
  () =>
    (!kept.value?.tax_id && !!absorbed.value?.tax_id) ||
    (!kept.value?.address && !!absorbed.value?.address),
);

const explain = (r: ApiFailure) =>
  r.status === 404 || r.type === PROBLEM.supplierNotFound
    ? t("suppliers.merge.gone")
    : r.offline
      ? t("errors.network")
      : r.type === PROBLEM.dataModified
        ? t("suppliers.merge.changed")
        : t(problemMessageKey(r));

async function search(q: string) {
  const mySeq = ++searchSeq;
  const r = store.observe(await searchSuppliers(q));
  if (mySeq !== searchSeq) return;
  searchFailure.value = r.ok ? "" : explain(r);
  searched.value = r.ok ? q : null;
  if (r.ok) results.value = r.data.items;
}
async function pick(option: ComboOption) {
  const mySeq = ++pickSeq;
  pickedLabel.value = option.label;
  text.value = option.label;
  failure.value = "";
  other.value = null;
  picking.value = true;
  const [first, second] = await Promise.all([
    getSupplier(props.supplier.id),
    getSupplier(option.id),
  ]);
  if (mySeq !== pickSeq) return;
  picking.value = false;
  if (!first.ok || !second.ok) {
    const failed = first.ok ? (second as ApiFailure) : first;
    failure.value = explain(failed);
    stale ||= failed.status === 404;
    return;
  }
  mine.value = first.data;
  other.value = second.data;
  keepId.value = first.data.id;
}
watch(text, (value) => {
  clearTimeout(timer);
  if (value === pickedLabel.value) return;
  // Al volver a escribir, lo elegido deja de valer: no se fusiona con quien ya no se ve.
  pickedLabel.value = null;
  pickSeq++;
  picking.value = false;
  other.value = null;
  timer = setTimeout(() => void search(value.trim()), SEARCH_DELAY_MS);
});
onBeforeUnmount(() => clearTimeout(timer));
void search("");

async function confirm() {
  if (!kept.value || !absorbed.value || merging.value) return;
  merging.value = true;
  failure.value = "";
  const r = store.observe(
    await mergeSuppliers(kept.value.id, {
      absorbed_id: absorbed.value.id,
      lock_version: kept.value.lock_version,
      absorbed_lock_version: absorbed.value.lock_version,
    }),
  );
  merging.value = false;
  if (r.ok) {
    emit("merged", r.data);
    return;
  }
  failure.value = explain(r);
  stale ||= r.status === 404 || r.type === PROBLEM.supplierNotFound;
  // Uno de los dos ha cambiado: hay que volver a elegirlo para ver cómo está ahora.
  if (r.type === PROBLEM.dataModified) {
    stale = true;
    other.value = null;
    text.value = "";
  }
}
function close() {
  if (stale) emit("stale");
  else emit("cancel");
}
</script>

<template>
  <ConfirmSheet
    write
    danger
    :title="t('suppliers.merge.title')"
    :confirm-label="t('suppliers.merge.confirm')"
    :cancel-label="t('suppliers.cancel')"
    :loading="merging"
    :confirm-disabled="!other"
    :disabled-reason="t('suppliers.merge.pickFirst')"
    @confirm="confirm"
    @cancel="close"
  >
    <!-- Sin elegir, hueco para que la lista desplegada quepa en la hoja. -->
    <div class="flex flex-col gap-3" :class="other ? '' : 'min-h-96'">
      <p>{{ t("suppliers.merge.intro", { name: supplier.name }) }}</p>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
      <BaseAlert v-if="searchFailure" tone="danger" :title="searchFailure" />
      <ComboBox
        v-model="text"
        :label="t('suppliers.merge.other')"
        :placeholder="t('suppliers.search')"
        :options="options"
        :maxlength="120"
        :results-label="t('suppliers.results', { count: options.length }, options.length)"
        @select="pick"
      />
      <p role="status" class="break-words text-sm text-muted">{{ noneFound }}</p>
      <p v-if="picking" role="status" class="text-sm text-muted">
        {{ t("suppliers.loadingOne") }}
      </p>
      <template v-if="kept && absorbed">
        <fieldset class="flex flex-col gap-2">
          <legend class="mb-1 font-semibold">{{ t("suppliers.merge.keep") }}</legend>
          <label
            v-for="s in both"
            :key="s.id"
            class="flex min-h-14 items-start gap-3 rounded-md border border-border bg-surface p-3"
          >
            <input
              v-model="keepId"
              type="radio"
              :name="`${uid}-keep`"
              :value="s.id"
              :disabled="merging"
              class="mt-1 h-5 w-5 shrink-0"
            />
            <span class="flex min-w-0 flex-col">
              <span class="break-words font-semibold">{{ s.name }}</span>
              <span class="text-sm">{{ s.tax_id ?? t("suppliers.noTaxId") }}</span>
              <span class="break-words text-sm">{{ s.address ?? t("suppliers.noAddress") }}</span>
              <span class="text-sm text-muted">
                {{ t("suppliers.count", { count: s.purchase_count }, s.purchase_count) }}
              </span>
            </span>
          </label>
        </fieldset>
        <BaseAlert
          v-if="differentTaxId"
          tone="warning"
          :title="t('suppliers.merge.differentTaxId', { taxId: absorbed.tax_id })"
        />
        <p data-testid="merge-summary">
          {{
            t(
              "suppliers.merge.moves",
              { count: absorbed.purchase_count, kept: kept.name },
              absorbed.purchase_count,
            )
          }}
          <template v-if="fills">{{ t("suppliers.merge.fills") }}</template>
          {{ t("suppliers.merge.irreversible", { absorbed: absorbed.name }) }}
        </p>
      </template>
    </div>
  </ConfirmSheet>
</template>
