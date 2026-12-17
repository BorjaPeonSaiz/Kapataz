<script setup lang="ts">
// Editor del borrador (docs/07 §5): cabecera con estado de guardado, datos, líneas con su origen
// del precio, totales del servidor, panel de datos que faltan y barra con «Vista previa».
// Se guarda solo (useQuoteDraft); no hay botón «Guardar borrador».
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  RouterLink,
  useRoute,
  useRouter,
} from "vue-router";
import { problemMessageKey } from "@/api/problem";
import type { MissingItem } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MoreMenu, { type MenuItem } from "@/components/base/MoreMenu.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import { listCatalogItems, type CatalogItem } from "@/features/catalog/api";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatDate, formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { quoteAction, type Quote } from "./api";
import { isBlank } from "@/lib/decimal";
import type { LineField, LineForm } from "./draftForm";
import DuplicateSheet from "./DuplicateSheet.vue";
import MissingDataPanel from "./MissingDataPanel.vue";
import QuoteLineCard from "./QuoteLineCard.vue";
import QuoteStatusBadge from "./QuoteStatusBadge.vue";
import QuoteTotals from "./QuoteTotals.vue";
import QuoteVersions from "./QuoteVersions.vue";
import SaveCatalogSheet from "./SaveCatalogSheet.vue";
import { versionDisplayState } from "./status";
import { useQuoteDraft, type LostItem } from "./useQuoteDraft";
import { useSampleCounts } from "./useSampleCounts";

const props = defineProps<{
  quote: Quote;
  /** Lo que el editor anterior no pudo guardar: se enseña en «Lo que habías escrito». */
  lost?: LostItem[];
}>();
const emit = defineEmits<{ refresh: [lost?: LostItem[]] }>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const quotes = useQuotesStore();
const draft = useQuoteDraft(props.quote, props.lost);
const form = draft.form;
const samplesOf = useSampleCounts(form);

const root = ref<HTMLElement | null>(null);
const title = ref<HTMLElement | null>(null);
const addButton = ref<InstanceType<typeof BaseButton> | null>(null);
const catalog = ref<CatalogItem[]>([]);
const openKey = ref<string | null>(null);
const dataOpen = ref(false);
const showMissing = ref(route.query.faltan !== undefined);
const sheet = ref<"discard" | "duplicate" | "leave" | null>(null);
const catalogLine = ref<LineForm | null>(null);
const actionError = ref("");
const busy = ref(false);
let leaveResolve: ((value: boolean) => void) | null = null;
let leaving = false;

const version = computed(() => draft.version.value);
const q = computed(() => draft.quote.value);
const totals = computed(() => draft.totals.value);
// Con la suscripción terminada no se llega aquí: `QuoteView` abre la ficha (RN-12).
const frozen = draft.readonly;
const pending = computed(() => totals.value.vat_status === "pending");
const isNewVersion = computed(() => q.value.in_force_version !== null && version.value.version > 1);
const prevVersion = computed(() => q.value.in_force_version ?? version.value.version - 1);
const showDwelling = computed(
  () => form.recipientType !== null && form.recipientType !== "business",
);
const totalLabel = computed(() =>
  pending.value ? t("quotes.totals.totalNoVat") : t("quotes.totals.total"),
);
const totalValue = computed(() =>
  formatMoney(pending.value ? totals.value.base : totals.value.total),
);
const duplicateFrom = computed(() =>
  typeof route.query.copia === "string" ? route.query.copia : "",
);
const menuItems = computed<MenuItem[]>(() => {
  const items: MenuItem[] = [{ key: "duplicate", label: t("quotes.editor.duplicate.menu") }];
  if (isNewVersion.value) {
    items.push({ key: "discard", label: t("quotes.editor.discardVersion.menu") });
  }
  return items;
});
const validUntil = computed(() => formatDate(version.value.valid_until));
const needsAttention = computed(
  () => draft.missing.value.length > 0 || form.recipientType === null,
);
const showStatusAction = computed(() =>
  ["offline", "error", "invalid"].includes(draft.saveState.value),
);

// --- Líneas ---------------------------------------------------------------------------------

// Con el panel de lo que falta abierto, cada campo afectado lo dice también en su sitio.
const isMissing = (field: string, lineId?: string | null) =>
  showMissing.value &&
  draft.missing.value.some(
    (m) => m.field === field && (lineId === undefined || m.line_id === lineId),
  );
const recipientMissing = computed(() => isMissing("recipient_type") && form.recipientType === null);
const dwellingMissing = computed(
  () => isMissing("dwelling_over_two_years") && form.dwelling === null,
);

const lineErrors = (line: LineForm): Partial<Record<LineField, string>> => ({
  description: draft.fieldError(line.key, "description"),
  quantity: draft.fieldError(line.key, "quantity"),
  unitPrice:
    draft.fieldError(line.key, "unitPrice") ||
    (line.id !== null && isBlank(line.unitPrice) && isMissing("line_price", line.id)
      ? t("quotes.lines.error.missingPrice")
      : ""),
  discount: draft.fieldError(line.key, "discount"),
});

const canSaveCatalog = (l: LineForm) =>
  !isBlank(l.description) &&
  !isBlank(l.unit) &&
  !isBlank(l.unitPrice) &&
  l.priceSource.kind !== "catalog" &&
  !l.catalogItemId;

const lineEl = (key: string) => root.value?.querySelector<HTMLElement>(`[data-line-key="${key}"]`);
const fieldEl = (key: string, field: string) =>
  lineEl(key)?.querySelector<HTMLElement>(
    `[data-field="${field}"] input, [data-field="${field}"] select`,
  );

async function openLine(key: string, field?: string) {
  openKey.value = key;
  if (!field) return;
  await nextTick();
  fieldEl(key, field)?.focus();
}

function toggleLine(key: string) {
  openKey.value = openKey.value === key ? null : key;
}

async function addLine() {
  const key = draft.addLine();
  await openLine(key, "description");
}

async function removeLine(key: string) {
  const { next } = draft.removeLine(key);
  if (openKey.value === key) openKey.value = null;
  await nextTick();
  const target = next ? lineEl(next)?.querySelector<HTMLElement>("button") : null;
  (target ?? (addButton.value?.$el as HTMLElement | undefined))?.focus();
}

async function moveLine(key: string, delta: -1 | 1) {
  draft.moveLine(key, delta);
  await nextTick();
  lineEl(key)?.querySelector<HTMLElement>("button")?.focus();
}

function pickCatalog(key: string, item: CatalogItem) {
  draft.applyCatalog(key, item);
  // El concepto elegido rellena el resto: el foco pasa a la cantidad.
  void nextTick(() => fieldEl(key, "quantity")?.focus());
}

async function reloadCatalog() {
  const r = quotes.observe(await listCatalogItems());
  if (r.ok) catalog.value = r.data.items;
}

function onCatalogSaved(item: CatalogItem, updated: boolean) {
  const line = catalogLine.value;
  catalogLine.value = null;
  if (line) draft.linkToCatalog(line.key, item.id);
  draft.announcement.value = t(updated ? "quotes.saveCatalog.updated" : "quotes.saveCatalog.done");
  void reloadCatalog();
}

// --- Navegar a un dato que falta -----------------------------------------------------------------

/** «Guardar ahora»: si hay errores, el foco va al primero. */
async function saveNow() {
  if (!(await draft.saveNow())) await focusFirstError();
}

async function focusFirstError() {
  const first = draft.errors.value.keys().next().value;
  if (!first) return;
  if (first === "validityDays") {
    await focusData("validityDays");
    return;
  }
  const [, key = "", field = ""] = first.split(":");
  await openLine(key, field);
}

async function focusData(field: string) {
  dataOpen.value = true;
  await nextTick();
  root.value
    ?.querySelector<HTMLElement>(`[data-field="${field}"] input, [data-field="${field}"] textarea`)
    ?.focus();
}

async function complete(item: MissingItem | { field: string; line_id?: string | null }) {
  if (item.field === "recipient_type" || item.field === "dwelling_over_two_years") {
    await focusData(item.field);
  } else if (item.field === "lines") {
    await addLine();
  } else if (item.field === "line_price") {
    const line = form.lines.find((l) => l.id === item.line_id);
    if (line) await openLine(line.key, "unitPrice");
  }
}

function onTotalsComplete(field: "recipient_type" | "dwelling_over_two_years") {
  void complete({ field });
}

// --- Acciones del menú «Más» ------------------------------------------------------------------

async function onMenu(key: string) {
  actionError.value = "";
  if (key === "discard") sheet.value = "discard";
  else if (key === "duplicate") {
    // La copia sale de lo guardado: antes tiene que estar todo.
    if (await draft.flush()) sheet.value = "duplicate";
    else {
      actionError.value = t("quotes.editor.duplicate.saveFirst");
      draft.attempted.value = true;
      await focusFirstError();
    }
  }
}

async function discardVersion() {
  if (busy.value) return;
  busy.value = true;
  actionError.value = "";
  // Un guardado a medias cambiaría el `lock_version` y daría un 409 sin motivo.
  await draft.settle();
  const r = quotes.observe(await quoteAction(q.value.id, "discard-version", q.value.lock_version));
  busy.value = false;
  if (!r.ok) {
    draft.commit();
    actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    sheet.value = null;
    return;
  }
  leaving = true;
  sheet.value = null;
  await router.push({
    name: "quote",
    params: { id: q.value.id },
    query: { aviso: "descartada" },
  });
  // La ruta es la misma: hay que volver a leer para pasar a la ficha de la versión enviada.
  emit("refresh");
}

async function onDuplicated(copy: Quote) {
  leaving = true;
  sheet.value = null;
  await router.push({
    name: "quote",
    params: { id: copy.id },
    query: { copia: q.value.number },
  });
}

// --- Conflicto -------------------------------------------------------------------------------

async function reload() {
  if (await draft.reload()) {
    openKey.value = null;
    await nextTick();
    title.value?.focus();
  }
}

async function newVersion() {
  // Se vuelve a leer para tener el `lock_version` actual: el que hay ya no vale.
  if (!(await draft.reload())) return;
  const r = quotes.observe(await quoteAction(q.value.id, "revise", q.value.lock_version));
  if (!r.ok) {
    actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  leaving = true;
  emit("refresh", draft.lost.value);
}

// --- Salir con cambios sin guardar -------------------------------------------------------------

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
  return leaving || (await draft.flush()) || askLeave();
}
onBeforeRouteLeave(canLeave);
// De un presupuesto a otro la ruta es la misma y solo cambia el id.
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || canLeave());

/** Cerrar o recargar la pestaña: el navegador pregunta si queda algo sin guardar. */
function onBeforeUnload(event: BeforeUnloadEvent) {
  if (draft.dirty.value && !leaving) event.preventDefault();
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

// --- Arranque ----------------------------------------------------------------------------------

onMounted(async () => {
  dataOpen.value = needsAttention.value;
  void reloadCatalog();
  const campo = route.query.campo;
  const linea = route.query.linea;
  await nextTick();
  if (typeof campo === "string") {
    if (campo === "lines") await addLine();
    else await focusData(campo);
  } else if (typeof linea === "string") {
    const line = form.lines.find((l) => l.id === linea);
    if (line) await openLine(line.key, "unitPrice");
  }
});
</script>

<template>
  <main id="contenido" ref="root" class="mx-auto max-w-column p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <div class="flex items-center justify-between gap-2">
        <RouterLink
          :to="{ name: 'quotes' }"
          class="focus-ring inline-flex min-h-11 items-center rounded-full px-3 font-semibold"
        >
          ‹ {{ t("quotes.back") }}
        </RouterLink>
        <MoreMenu
          v-if="menuItems.length"
          :label="t('quotes.editor.menuLabel')"
          :button-label="t('quotes.more')"
          :items="menuItems"
          @select="onMenu"
        />
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <h1
          ref="title"
          tabindex="-1"
          class="num font-display text-2xl text-text outline-none focus-visible:outline-2"
        >
          {{ q.number }}
        </h1>
        <QuoteStatusBadge :state="versionDisplayState(q, version)" />
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <p
          role="status"
          aria-live="off"
          class="text-sm"
          :class="
            ['offline', 'invalid'].includes(draft.saveState.value)
              ? 'font-semibold text-warning'
              : 'text-muted'
          "
          data-testid="save-status"
        >
          {{ draft.statusText.value }}
        </p>
        <BaseButton v-if="showStatusAction && !frozen" variant="ghost" @click="saveNow()">
          {{ t("quotes.editor.save.saveNow") }}
        </BaseButton>
      </div>
      <!-- Una sola región educada: el total tras guardar y los avisos puntuales. -->
      <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="live">
        {{ draft.announcement.value }}
      </p>
    </header>

    <div class="mt-3 flex flex-col gap-3">
      <BaseAlert
        v-if="isNewVersion"
        tone="info"
        quiet
        :title="t('quotes.editor.newVersion.banner', { n: version.version, prev: prevVersion })"
      />
      <BaseAlert
        v-if="duplicateFrom"
        tone="info"
        quiet
        :title="t('quotes.editor.duplicate.banner', { number: duplicateFrom })"
      />
      <BaseAlert
        v-if="draft.saveState.value === 'error'"
        tone="danger"
        :title="t('quotes.editor.save.error')"
      >
        {{ t(draft.saveErrorKey.value) }}
        <template #actions>
          <BaseButton variant="secondary" @click="draft.retry()">
            {{ t("quotes.editor.save.retry") }}
          </BaseButton>
        </template>
      </BaseAlert>
      <BaseAlert v-if="actionError" tone="danger" :title="actionError" />

      <BaseAlert
        v-if="draft.conflict.value === 'modified'"
        tone="danger"
        :title="t('quotes.conflict.title')"
      >
        {{ t("quotes.conflict.body") }}
        <p v-if="draft.saveErrorKey.value" class="mt-2 font-semibold">
          {{ t(draft.saveErrorKey.value) }}
        </p>
        <template #actions>
          <BaseButton :loading="draft.reloading.value" @click="reload">
            {{ t("quotes.conflict.reload") }}
          </BaseButton>
        </template>
      </BaseAlert>
      <BaseAlert
        v-if="draft.conflict.value === 'locked'"
        tone="danger"
        :title="t('quotes.conflict.locked.title')"
      >
        {{ t("quotes.conflict.locked.body") }}
        <p v-if="draft.saveErrorKey.value" class="mt-2 font-semibold">
          {{ t(draft.saveErrorKey.value) }}
        </p>
        <template #actions>
          <BaseButton @click="newVersion">{{ t("quotes.conflict.locked.newVersion") }}</BaseButton>
          <BaseButton variant="secondary" @click="emit('refresh')">
            {{ t("quotes.conflict.locked.view") }}
          </BaseButton>
        </template>
      </BaseAlert>

      <section
        v-if="draft.lost.value.length"
        class="rounded-md border border-border-strong bg-surface p-3"
      >
        <h2 class="font-sans text-base font-semibold text-text">{{ t("quotes.conflict.mine") }}</h2>
        <ul class="mt-2 flex list-disc flex-col gap-1 pl-5 text-text">
          <li v-for="(item, i) in draft.lost.value" :key="i" class="break-words">
            {{ t("quotes.conflict.mineItem", { field: item.field, value: item.value }) }}
          </li>
        </ul>
        <BaseButton class="mt-3" variant="secondary" @click="draft.lost.value = []">
          {{ t("quotes.conflict.mineDone") }}
        </BaseButton>
      </section>

      <MissingDataPanel
        v-if="showMissing"
        :missing="draft.missing.value"
        :lines="form.lines"
        @complete="complete"
      />
    </div>

    <div class="mt-4 lg:grid lg:grid-cols-[1fr_22rem] lg:items-start lg:gap-8">
      <div class="flex min-w-0 flex-col gap-4">
        <BaseDisclosure v-model="dataOpen" :label="t('quotes.editor.data')">
          <div class="flex flex-col gap-4" data-testid="quote-data">
            <div class="flex flex-col gap-1">
              <span class="text-sm font-medium text-text">{{ t("quotes.editor.customer") }}</span>
              <p class="break-words text-text" data-testid="customer-name">{{ q.customer.name }}</p>
              <p class="text-sm text-muted">{{ t("quotes.editor.customerHelp") }}</p>
            </div>

            <BaseField
              v-model="form.subject"
              data-field="subject"
              :label="t('quotes.editor.subject')"
              :maxlength="200"
              autocomplete="off"
              :readonly="frozen"
              @focusout="draft.commit()"
            />

            <fieldset
              class="flex flex-col gap-1"
              role="radiogroup"
              data-field="recipient_type"
              :disabled="frozen"
              :aria-invalid="recipientMissing || undefined"
              :aria-describedby="recipientMissing ? 'recipient-missing' : undefined"
            >
              <legend class="text-sm font-medium text-text">
                {{ t("quotes.editor.recipient.legend") }}
              </legend>
              <p
                v-if="recipientMissing"
                id="recipient-missing"
                class="text-sm font-semibold text-danger"
              >
                <span aria-hidden="true">(!)</span> {{ t("quotes.missing.choose") }}
              </p>
              <label
                v-for="r in ['private', 'community', 'rented_dwelling', 'business'] as const"
                :key="r"
                class="flex min-h-11 cursor-pointer items-start gap-3 py-2 text-text"
              >
                <input
                  v-model="form.recipientType"
                  type="radio"
                  name="recipient"
                  :value="r"
                  class="focus-ring mt-1 h-5 w-5 shrink-0"
                  @change="draft.commit()"
                />
                <span class="flex flex-col">
                  {{ t(`quotes.editor.recipient.${r}`) }}
                  <span v-if="r === 'private'" class="text-sm text-muted">
                    {{ t("quotes.editor.recipient.privateHelp") }}
                  </span>
                  <span v-if="r === 'rented_dwelling'" class="text-sm text-muted">
                    {{ t("quotes.editor.recipient.rented_dwellingHelp") }}
                  </span>
                </span>
              </label>
              <BaseDisclosure :label="t('quotes.editor.recipient.why')">
                <p class="text-sm text-text">{{ t("quotes.editor.recipient.whyBody") }}</p>
              </BaseDisclosure>
            </fieldset>

            <fieldset
              v-if="showDwelling"
              class="flex flex-col gap-1"
              role="radiogroup"
              data-field="dwelling_over_two_years"
              :disabled="frozen"
              :aria-invalid="dwellingMissing || undefined"
              :aria-describedby="dwellingMissing ? 'dwelling-missing' : undefined"
            >
              <legend class="text-sm font-medium text-text">
                {{ t("quotes.editor.dwelling.legend") }}
              </legend>
              <p
                v-if="dwellingMissing"
                id="dwelling-missing"
                class="text-sm font-semibold text-danger"
              >
                <span aria-hidden="true">(!)</span> {{ t("quotes.missing.choose") }}
              </p>
              <div class="flex gap-4">
                <label class="flex min-h-11 cursor-pointer items-center gap-2 text-text">
                  <input
                    v-model="form.dwelling"
                    type="radio"
                    name="dwelling"
                    :value="true"
                    class="focus-ring h-5 w-5"
                    @change="draft.commit()"
                  />
                  {{ t("quotes.editor.dwelling.yes") }}
                </label>
                <label class="flex min-h-11 cursor-pointer items-center gap-2 text-text">
                  <input
                    v-model="form.dwelling"
                    type="radio"
                    name="dwelling"
                    :value="false"
                    class="focus-ring h-5 w-5"
                    @change="draft.commit()"
                  />
                  {{ t("quotes.editor.dwelling.no") }}
                </label>
              </div>
            </fieldset>

            <BaseField
              v-model="form.validityDays"
              data-field="validityDays"
              :label="t('quotes.editor.valid.label')"
              inputmode="numeric"
              autocomplete="off"
              :hint="validUntil ? t('quotes.editor.valid.until', { date: validUntil }) : undefined"
              :error="draft.validityMessage()"
              :readonly="frozen"
              @focusout="
                draft.touch('validityDays');
                draft.commit();
              "
            />

            <BaseDisclosure :label="t('quotes.editor.notes')">
              <div class="flex flex-col gap-1" data-field="conditions">
                <label for="quote-notes" class="sr-only">{{ t("quotes.editor.notes") }}</label>
                <textarea
                  id="quote-notes"
                  v-model="form.conditions"
                  rows="5"
                  maxlength="2000"
                  :readonly="frozen"
                  aria-describedby="quote-notes-help"
                  class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text read-only:bg-surface-alt"
                  @focusout="draft.commit()"
                />
                <p id="quote-notes-help" class="text-sm text-muted">
                  {{ t("quotes.editor.notesHelp") }}
                </p>
              </div>
            </BaseDisclosure>
          </div>
        </BaseDisclosure>

        <section class="flex flex-col gap-3" aria-labelledby="lines-title">
          <h2 id="lines-title" class="font-display text-xl text-text">
            {{ t("quotes.lines.title") }}
          </h2>
          <BaseAlert
            v-if="draft.removed.value"
            tone="info"
            quiet
            :title="
              t('quotes.lines.removed', {
                concept: draft.removed.value.line.description || t('quotes.lines.untitled'),
              })
            "
          >
            <template #actions>
              <BaseButton variant="secondary" @click="draft.undoRemove()">{{
                t("quotes.lines.undo")
              }}</BaseButton>
            </template>
          </BaseAlert>
          <p v-if="!form.lines.length" class="text-muted">{{ t("quotes.lines.empty") }}</p>
          <ul v-else class="flex flex-col gap-2" :aria-label="t('quotes.lines.title')">
            <QuoteLineCard
              v-for="(line, i) in form.lines"
              :key="line.key"
              :data="line"
              :index="i"
              :count="form.lines.length"
              :open="openKey === line.key"
              :readonly="frozen"
              :errors="lineErrors(line)"
              :catalog="catalog"
              :can-save-catalog="canSaveCatalog(line)"
              :stale="draft.stale.value"
              :samples="samplesOf(line)"
              @toggle="toggleLine(line.key)"
              @remove="removeLine(line.key)"
              @move="(d) => moveLine(line.key, d)"
              @commit="draft.commit()"
              @propose="draft.requestProposal(line.key)"
              @touch="(f) => draft.touch(line.key, f)"
              @pick="(item) => pickCatalog(line.key, item)"
              @save-catalog="catalogLine = line"
              @set-price="openLine(line.key, 'unitPrice')"
            />
          </ul>
          <div>
            <BaseButton v-if="!frozen" ref="addButton" variant="secondary" @click="addLine">
              + {{ t("quotes.lines.add") }}
            </BaseButton>
          </div>
        </section>

        <QuoteVersions :quote="q" />
      </div>

      <aside class="mt-6 flex flex-col gap-4 lg:sticky lg:top-4 lg:mt-0">
        <QuoteTotals
          :totals="totals"
          :calculating="draft.calculating.value"
          :stale="draft.stale.value"
          :completable="!frozen"
          @complete="onTotalsComplete"
        />
        <LinkButton
          :to="{ name: 'quote-pdf', params: { id: q.id } }"
          size="lg"
          block
          class="hidden lg:inline-flex"
        >
          {{ t("quotes.editor.preview") }}
        </LinkButton>
      </aside>
    </div>

    <StickyBar class="lg:hidden" :label="t('quotes.editor.previewBar')">
      <p class="flex flex-col" :class="draft.stale.value ? 'opacity-60' : ''">
        <span class="text-sm text-muted">{{ totalLabel }}</span>
        <span class="num text-lg font-bold text-text">{{ totalValue }}</span>
      </p>
      <LinkButton :to="{ name: 'quote-pdf', params: { id: q.id } }" size="lg">
        {{ t("quotes.editor.preview") }}
      </LinkButton>
    </StickyBar>

    <ConfirmSheet
      v-if="sheet === 'discard'"
      danger
      :title="t('quotes.discardVersion.title')"
      :body="t('quotes.discardVersion.body', { n: version.version, prev: prevVersion })"
      :confirm-label="t('quotes.discardVersion.confirm')"
      :cancel-label="t('quotes.discardVersion.cancel')"
      :loading="busy"
      @confirm="discardVersion"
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
    <DuplicateSheet
      v-if="sheet === 'duplicate'"
      :quote="q"
      @done="onDuplicated"
      @cancel="sheet = null"
    />
    <SaveCatalogSheet
      v-if="catalogLine"
      :line="catalogLine"
      :catalog="catalog"
      @saved="onCatalogSaved"
      @cancel="catalogLine = null"
    />
  </main>
</template>
