<script setup lang="ts">
// Ficha de un proveedor (docs/11 §6.3, RF-CM-02): sus datos, sus compras, y corregirlo, fusionarlo
// con otro o borrarlo. Solo se borra sin compras; con ellas, la ficha dice qué se puede hacer.
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import { failedState, type ViewState } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import LoadState from "@/components/base/LoadState.vue";
import { useQuotesStore } from "@/stores/quotes";
import { deleteSupplier, getSupplier, type SupplierDetail } from "./api";
import SupplierMergeSheet from "./SupplierMergeSheet.vue";
import SupplierSheet from "./SupplierSheet.vue";

const props = defineProps<{ id: string }>();
const { t } = useI18n();
const router = useRouter();
const store = useQuotesStore();

const state = ref<ViewState>("loading");
const supplier = ref<SupplierDetail | null>(null);
const sheet = ref<"edit" | "merge" | "delete" | null>(null);
const notice = ref("");
const deleting = ref(false);
const failure = ref("");
const title = ref<HTMLElement | null>(null);
let seq = 0;

const readOnly = computed(() => store.readOnly);

async function load() {
  const mine = ++seq;
  state.value = "loading";
  const r = store.observe(await getSupplier(props.id));
  if (mine !== seq) return;
  if (r.ok) {
    supplier.value = r.data;
    state.value = "ready";
  } else state.value = r.status === 404 ? "notFound" : failedState(r);
}
watch(
  () => props.id,
  (id) => {
    // Tras fusionarlo en otro, ya se tiene la ficha del que se ha quedado.
    if (supplier.value?.id === id) return;
    notice.value = "";
    void load();
  },
  { immediate: true },
);

/** Lo que estaba en la hoja ya se ve en la ficha: el foco va al título, que sigue ahí. */
async function done(saved: SupplierDetail, text: string) {
  supplier.value = saved;
  notice.value = text;
  sheet.value = null;
  await nextTick();
  title.value?.focus();
}
async function onMerged(kept: SupplierDetail) {
  await done(kept, t("suppliers.merge.done", { name: kept.name }));
  if (kept.id !== props.id) {
    await router.replace({ name: "supplier", params: { id: kept.id } });
  }
}
async function remove() {
  const current = supplier.value;
  if (!current || deleting.value) return;
  deleting.value = true;
  failure.value = "";
  const r = store.observe(await deleteSupplier(current.id, current.lock_version));
  deleting.value = false;
  // Borrado desde otra pestaña es lo mismo que borrado.
  if (r.ok || r.status === 404) {
    await router.replace({ name: "suppliers" });
    return;
  }
  if (r.type === PROBLEM.dataModified) {
    onStale();
    return;
  }
  sheet.value = null;
  failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
  // Otra pestaña le ha dado una compra: se enseña como está ahora.
  if (r.type === PROBLEM.supplierHasPurchases) await reload();
}
/** El botón que abrió la hoja se desmonta al cargar: el foco va al título. */
async function reload() {
  await load();
  await nextTick();
  title.value?.focus();
}
/** Cambiado desde otra pestaña: se dice y se enseña lo último. */
function onStale() {
  sheet.value = null;
  failure.value = t("suppliers.changed");
  void reload();
}
/** La hoja de fusión ya lo ha dicho: aquí solo se enseña lo último. */
function onMergeStale() {
  sheet.value = null;
  void reload();
}
function open(next: "edit" | "merge" | "delete") {
  notice.value = "";
  failure.value = "";
  sheet.value = next;
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <RouterLink
      :to="{ name: 'suppliers' }"
      class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
    >
      ‹ {{ t("suppliers.title") }}
    </RouterLink>

    <BaseAlert v-if="failure" tone="danger" :title="failure" />
    <BaseAlert v-if="state === 'notFound'" tone="danger" :title="t('suppliers.notFound')" />
    <LoadState
      v-else-if="state !== 'ready'"
      :state="state"
      :loading="t('suppliers.loadingOne')"
      :error="t('suppliers.errorOne')"
      @retry="load"
    />
    <template v-else-if="supplier">
      <h1
        ref="title"
        tabindex="-1"
        class="break-words font-display text-2xl text-text outline-none"
      >
        {{ supplier.name }}
      </h1>
      <BaseAlert v-if="readOnly" tone="info" :title="t('suppliers.readOnly')" quiet />
      <BaseAlert v-if="notice" tone="success" :title="notice" />

      <section class="flex flex-col gap-3 rounded-md border border-border bg-surface p-4">
        <dl class="flex flex-col gap-3 text-text">
          <div>
            <dt class="text-sm text-muted">{{ t("suppliers.taxId") }}</dt>
            <dd>{{ supplier.tax_id ?? t("suppliers.noTaxId") }}</dd>
          </div>
          <div>
            <dt class="text-sm text-muted">{{ t("suppliers.address") }}</dt>
            <dd class="break-words">{{ supplier.address ?? t("suppliers.noAddress") }}</dd>
          </div>
        </dl>
        <BaseButton v-if="!readOnly" variant="secondary" class="self-start" @click="open('edit')">
          {{ t("suppliers.edit.action") }}
        </BaseButton>
      </section>

      <section class="flex flex-col gap-3" aria-labelledby="supplier-purchases">
        <h2 id="supplier-purchases" class="font-display text-xl text-text">
          {{ t("purchases.title") }}
        </h2>
        <p class="text-text">
          {{ t("suppliers.count", { count: supplier.purchase_count }, supplier.purchase_count) }}
        </p>
        <LinkButton
          v-if="supplier.purchase_count"
          variant="secondary"
          class="self-start"
          :to="{ name: 'purchases', query: { proveedor: supplier.id, periodo: 'all' } }"
        >
          {{ t("suppliers.seePurchases") }}
        </LinkButton>
      </section>

      <section v-if="!readOnly" class="flex flex-col gap-3" aria-labelledby="supplier-duplicated">
        <h2 id="supplier-duplicated" class="font-display text-xl text-text">
          {{ t("suppliers.duplicated.title") }}
        </h2>
        <p class="text-text">{{ t("suppliers.duplicated.body") }}</p>
        <div class="flex flex-wrap gap-2">
          <BaseButton variant="secondary" @click="open('merge')">
            {{ t("suppliers.merge.action") }}
          </BaseButton>
          <BaseButton v-if="supplier.purchase_count === 0" variant="danger" @click="open('delete')">
            {{ t("suppliers.delete.action") }}
          </BaseButton>
        </div>
        <p v-if="supplier.purchase_count" class="text-sm text-muted">
          {{
            t(
              "suppliers.delete.blocked",
              { count: supplier.purchase_count },
              supplier.purchase_count,
            )
          }}
        </p>
      </section>

      <SupplierSheet
        v-if="sheet === 'edit'"
        :supplier="supplier"
        @saved="(saved) => done(saved, t('suppliers.edit.done'))"
        @stale="onStale"
        @cancel="sheet = null"
      />
      <SupplierMergeSheet
        v-if="sheet === 'merge'"
        :supplier="supplier"
        @merged="onMerged"
        @cancel="sheet = null"
        @stale="onMergeStale"
      />
      <ConfirmSheet
        v-if="sheet === 'delete'"
        write
        danger
        :title="t('suppliers.delete.title', { name: supplier.name })"
        :body="t('suppliers.delete.body')"
        :confirm-label="t('suppliers.delete.confirm')"
        :cancel-label="t('suppliers.cancel')"
        :loading="deleting"
        @confirm="remove"
        @cancel="sheet = null"
      />
    </template>
  </main>
</template>
