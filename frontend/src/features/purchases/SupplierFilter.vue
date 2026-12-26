<script setup lang="ts">
// Filtro por proveedor (docs/10 §8): se busca al escribir; con el campo vacío, todos.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import ComboBox, { type ComboOption } from "@/components/base/ComboBox.vue";
import { useQuotesStore } from "@/stores/quotes";
import { searchSuppliers, type Supplier } from "./api";

const SEARCH_DELAY_MS = 250;

const props = defineProps<{
  /** Id del elegido; vacío, todos. */
  supplierId: string;
  /** Su nombre, si se sabe por las compras que se enseñan: la URL solo trae el id. */
  knownName?: string;
}>();
const emit = defineEmits<{ select: [id: string] }>();

const { t } = useI18n();
const store = useQuotesStore();
const results = ref<Supplier[]>([]);
const picked = ref<{ id: string; name: string } | null>(null);
const text = ref("");
/** Con el foco dentro, lo que se escribe no se toca. */
let typing = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let seq = 0;

const chosenName = computed(() => {
  if (!props.supplierId) return "";
  if (picked.value?.id === props.supplierId) return picked.value.name;
  return t("purchases.supplier.chosen");
});
// El nombre se fija en cuanto se sabe: la siguiente búsqueda puede no traerlo.
watch(
  () => [props.supplierId, props.knownName, results.value] as const,
  ([id, known, found]) => {
    if (!id || picked.value?.id === id) return;
    const name = known ?? found.find((s) => s.id === id)?.name;
    if (name) picked.value = { id, name };
  },
  { immediate: true },
);
const options = computed<ComboOption[]>(() => [
  ...(props.supplierId ? [{ id: "", label: t("purchases.supplier.all") }] : []),
  ...results.value.map((s) => ({
    id: s.id,
    label: s.name,
    ...(s.tax_id ? { hint: s.tax_id } : {}),
  })),
]);
const resultsLabel = computed(() =>
  t("purchases.supplier.results", { count: results.value.length }, results.value.length),
);

async function search(q: string) {
  const mine = ++seq;
  const r = store.observe(await searchSuppliers(q));
  if (mine === seq && r.ok) results.value = r.data.items;
}
function select(option: ComboOption) {
  picked.value = option.id ? { id: option.id, name: option.label } : null;
  text.value = option.id ? option.label : "";
  emit("select", option.id);
}
/** Lo escrito sin elegir nada no filtra: el campo vuelve a decir lo que hay puesto. */
function onBlur() {
  typing = false;
  text.value = chosenName.value;
}

watch(
  chosenName,
  (name) => {
    if (!typing) text.value = name;
  },
  { immediate: true },
);
watch(text, (value) => {
  clearTimeout(timer);
  if (value === chosenName.value) return;
  if (!value.trim() && props.supplierId) emit("select", "");
  timer = setTimeout(() => void search(value.trim()), SEARCH_DELAY_MS);
});
onBeforeUnmount(() => clearTimeout(timer));
void search("");
</script>

<template>
  <ComboBox
    v-model="text"
    :label="t('purchases.supplier.label')"
    :placeholder="t('purchases.supplier.all')"
    :options="options"
    :results-label="resultsLabel"
    @select="select"
    @focus="typing = true"
    @blur="onBlur"
  />
</template>
