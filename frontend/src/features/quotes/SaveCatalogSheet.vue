<script setup lang="ts">
// «Guardar en el catálogo» (RF-CF-02, docs/07 §5.4): hoja con los datos de la línea. Si ya hay un
// concepto igual, ofrece actualizar su precio, guardar aparte (con otro nombre) o volver.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import { createCatalogItem, updateCatalogItem, type CatalogItem } from "@/features/catalog/api";
import CatalogItemFields from "@/features/catalog/CatalogItemFields.vue";
import {
  catalogBody,
  catalogErrors,
  draftFromItem,
  type CatalogDraft,
  type CatalogErrors,
} from "@/features/catalog/form";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { MONEY, parseDecimal } from "@/lib/decimal";
import type { LineForm } from "./draftForm";

const props = defineProps<{ line: LineForm; catalog: CatalogItem[] }>();
const emit = defineEmits<{ saved: [item: CatalogItem, updated: boolean]; cancel: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();

const draft = ref<CatalogDraft>({
  concept: props.line.description.trim(),
  unit: props.line.unit || "ud",
  price: props.line.unitPrice,
  isMaterial: props.line.isMaterial,
});
const mode = ref<"form" | "exists">("form");
const errors = ref<CatalogErrors>({});
const duplicate = ref(false);
const failure = ref("");
const busy = ref(false);

const norm = (s: string) => s.trim().toLowerCase();
const existing = computed(
  () => props.catalog.find((c) => norm(c.concept) === norm(draft.value.concept)) ?? null,
);
const newPrice = computed(() => formatMoney(parseDecimal(draft.value.price, MONEY) ?? ""));

const newReference = () => catalogBody(draft.value).reference_price;

async function run(task: () => ReturnType<typeof createCatalogItem>, updated: boolean) {
  busy.value = true;
  failure.value = "";
  try {
    const r = quotes.observe(await task());
    if (r.ok) emit("saved", r.data, updated);
    else if (r.type === PROBLEM.catalogItemDuplicate) {
      duplicate.value = true;
      mode.value = existing.value ? "exists" : "form";
    } else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  } finally {
    busy.value = false;
  }
}

function confirm() {
  if (busy.value) return;
  if (mode.value === "exists" && existing.value) {
    // La hoja solo habla del precio: la unidad y «Es material» del catálogo no se tocan.
    const body = { ...catalogBody(draftFromItem(existing.value)), reference_price: newReference() };
    void run(() => updateCatalogItem(existing.value!.id, body), true);
    return;
  }
  errors.value = catalogErrors(draft.value);
  if (errors.value.concept || errors.value.price) return;
  if (existing.value) {
    mode.value = "exists";
    return;
  }
  void run(() => createCatalogItem(catalogBody(draft.value)), false);
}

// «Guardar como concepto aparte»: vuelve al formulario para cambiar el nombre.
function separate() {
  mode.value = "form";
  duplicate.value = true;
}
</script>

<template>
  <ConfirmSheet
    write
    :title="t('quotes.saveCatalog.title')"
    :confirm-label="
      mode === 'exists' ? t('quotes.saveCatalog.update') : t('quotes.saveCatalog.save')
    "
    :cancel-label="t('quotes.saveCatalog.cancel')"
    :extra-label="mode === 'exists' ? t('quotes.saveCatalog.separate') : undefined"
    :loading="busy"
    @confirm="confirm"
    @extra="separate"
    @cancel="emit('cancel')"
  >
    <p v-if="mode === 'exists' && existing" class="text-text">
      {{
        t("quotes.saveCatalog.exists", {
          concept: existing.concept,
          price: formatMoney(existing.reference_price),
          newPrice,
        })
      }}
    </p>
    <CatalogItemFields v-else v-model="draft" :errors="errors" :duplicate="duplicate" />
    <BaseAlert v-if="failure" class="mt-3" tone="danger" :title="failure" />
  </ConfirmSheet>
</template>
