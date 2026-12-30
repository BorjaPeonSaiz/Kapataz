<script setup lang="ts">
// Hoja de alta y edición de un concepto (docs/07 §9.2). Cerrarla con datos escritos pide
// confirmación («Hay cambios sin guardar»). Un nombre repetido avisa en el propio campo.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import { createCatalogItem, updateCatalogItem, type CatalogItem } from "./api";
import CatalogItemFields from "./CatalogItemFields.vue";
import {
  catalogBody,
  catalogErrors,
  draftFromItem,
  emptyCatalogDraft,
  sameDraft,
  type CatalogDraft,
  type CatalogErrors,
} from "./form";

const props = defineProps<{ item?: CatalogItem | null }>();
const emit = defineEmits<{ saved: [item: CatalogItem]; cancel: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();

const initial: CatalogDraft = props.item ? draftFromItem(props.item) : emptyCatalogDraft();
const draft = ref<CatalogDraft>({ ...initial });
const errors = ref<CatalogErrors>({});
const duplicate = ref(false);
const failure = ref("");
const busy = ref(false);
const asking = ref(false);

const dirty = computed(() => !sameDraft(draft.value, initial));

async function save() {
  if (busy.value) return;
  errors.value = catalogErrors(draft.value);
  duplicate.value = false;
  if (errors.value.concept || errors.value.price) return;
  busy.value = true;
  failure.value = "";
  try {
    const body = catalogBody(draft.value);
    const r = quotes.observe(
      props.item ? await updateCatalogItem(props.item.id, body) : await createCatalogItem(body),
    );
    if (r.ok) emit("saved", r.data);
    else if (r.type === PROBLEM.catalogItemDuplicate) duplicate.value = true;
    else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  } finally {
    busy.value = false;
  }
}

function cancel() {
  if (dirty.value) asking.value = true;
  else emit("cancel");
}
</script>

<template>
  <ConfirmSheet
    v-if="!asking"
    write
    :title="item ? t('catalog.form.edit') : t('catalog.form.add')"
    :confirm-label="t('catalog.form.save')"
    :cancel-label="t('catalog.form.cancel')"
    :loading="busy"
    @confirm="save"
    @cancel="cancel"
  >
    <CatalogItemFields v-model="draft" :errors="errors" :duplicate="duplicate" />
    <BaseAlert v-if="failure" class="mt-3" tone="danger" :title="failure" />
  </ConfirmSheet>
  <ConfirmSheet
    v-else
    :title="t('catalog.form.unsaved')"
    :confirm-label="t('catalog.form.discard')"
    :cancel-label="t('catalog.form.stay')"
    danger
    @confirm="emit('cancel')"
    @cancel="asking = false"
  />
</template>
