<script setup lang="ts">
// Ficha de un presupuesto que ya no es borrador (docs/07 §7): solo lectura, con las acciones de
// su estado y un único botón primario. Sirve también para ver una versión concreta.
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { problemMessageKey } from "@/api/problem";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import MoreMenu, { type MenuItem } from "@/components/base/MoreMenu.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { formatDate } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { quoteAction, type Quote, type QuoteVersion } from "./api";
import DeliveryNotice from "./DeliveryNotice.vue";
import DuplicateSheet from "./DuplicateSheet.vue";
import PriceOrigin from "./PriceOrigin.vue";
import QuoteStatusBadge from "./QuoteStatusBadge.vue";
import QuoteTotals from "./QuoteTotals.vue";
import QuoteVersions from "./QuoteVersions.vue";
import { versionDisplayState } from "./status";
import { canSharePdf, pdfFilename, usePdfDelivery, type DeliveryMode } from "./usePdfDelivery";

const props = defineProps<{ quote: Quote; version: QuoteVersion }>();
const emit = defineEmits<{ updated: [quote: Quote]; refresh: [] }>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const quotes = useQuotesStore();

const title = ref<HTMLElement | null>(null);
const sheet = ref<"accept" | "reject" | "duplicate" | null>(null);
const busy = ref(false);
const failure = ref("");
const live = ref("");

const readOnly = computed(() => quotes.readOnly);
const inForce = computed(() => props.quote.in_force_version === props.version.version);
const state = computed(() => versionDisplayState(props.quote, props.version));
const superseded = computed(() => props.version.state === "superseded");
const hasDraft = computed(() => props.quote.has_unsent_version);
const draftVersion = computed(() => props.quote.current_version.version);
const showVersionTag = computed(() => props.version.version > 1 || props.quote.versions.length > 1);

const sentOn = computed(() => formatDate(props.version.sent_at));
const validUntil = computed(() => formatDate(props.version.valid_until));
const recipient = computed(() => {
  const r = props.version.recipient_type;
  if (!r) return t("quotes.detail.recipient.pending");
  const base = t(`quotes.detail.recipient.${r}`);
  const d = props.version.dwelling_over_two_years;
  if (r === "business" || d === null) return base;
  return `${base} · ${d ? t("quotes.detail.dwellingOver") : t("quotes.detail.dwellingUnder")}`;
});

const rows = computed<AmountRow[]>(() =>
  props.version.lines.map((l) => ({
    id: l.id,
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unit_price,
    discount: l.discount_pct,
    amount: l.amount,
  })),
);
const lineById = (id: string) => props.version.lines.find((l) => l.id === id);

// Acciones por estado (docs/07 §7.1). En solo lectura (RN-12) no se escribe nada.
const isSent = computed(() => state.value === "sent" && inForce.value && !superseded.value);
const canDecide = computed(() => isSent.value && !readOnly.value);
const canModify = computed(() => isSent.value && !readOnly.value);
const duplicateIsPrimary = computed(
  () => !readOnly.value && (state.value === "rejected" || state.value === "expired"),
);
// Facturar (docs/08 §8.3, CA-FA-26): el primario de un aceptado o facturado en parte.
const canInvoice = computed(
  () =>
    !readOnly.value &&
    inForce.value &&
    (state.value === "accepted" || state.value === "partially_invoiced"),
);
const showBilling = computed(() => inForce.value && state.value === "invoiced");
const menuItems = computed<MenuItem[]>(() =>
  readOnly.value || duplicateIsPrimary.value
    ? []
    : [{ key: "duplicate", label: t("quotes.detail.duplicate") }],
);
const pdfRoute = computed(() => ({
  name: "quote-pdf",
  params: { id: props.quote.id },
  // Sin versión, la ruta abre la actual, que puede ser un borrador posterior a esta.
  query:
    props.version.version === props.quote.current_version.version
      ? {}
      : { version: String(props.version.version) },
}));

// Descargar y compartir no piden hoja ni cambian el estado (docs/07 §7.1). Un rechazado, un
// caducado o una versión sustituida se descargan, pero no se ofrecen para compartir.
const pdf = usePdfDelivery();
const pdfMode = ref<DeliveryMode | null>(null);
watch(() => [props.quote.id, props.version.version, props.quote.lock_version], pdf.reset);
const canShare = computed(
  () =>
    canSharePdf() &&
    inForce.value &&
    !["draft", "rejected", "expired", "superseded"].includes(state.value),
);
async function deliver(mode: DeliveryMode) {
  if (pdfMode.value) return;
  pdfMode.value = mode;
  const ready =
    pdf.state.value === "ready" || (await pdf.load(props.quote.id, props.version.version));
  if (ready) await pdf.deliver(mode, pdfFilename(props.quote.number, props.version.version));
  pdfMode.value = null;
}

const avisoDescartada = computed(() => route.query.aviso === "descartada");

async function run(action: "accept" | "reject" | "revise") {
  if (busy.value) return;
  busy.value = true;
  failure.value = "";
  const r = quotes.observe(await quoteAction(props.quote.id, action, props.quote.lock_version));
  busy.value = false;
  sheet.value = null;
  if (!r.ok) {
    failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    // Si el presupuesto cambió en otro sitio o la acción ya no vale, se vuelve a leer.
    if (r.status === 409) emit("refresh");
    return;
  }
  if (action === "revise") {
    emit("updated", r.data);
    return;
  }
  live.value = t(action === "accept" ? "quotes.accept.done" : "quotes.reject.done", {
    number: props.quote.number,
  });
  emit("updated", r.data);
  await nextTick();
  title.value?.focus();
}

async function onDuplicated(copy: Quote) {
  sheet.value = null;
  await router.push({
    name: "quote",
    params: { id: copy.id },
    query: { copia: props.quote.number },
  });
}
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-8">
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
          @select="sheet = 'duplicate'"
        />
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <h1
          ref="title"
          tabindex="-1"
          class="num font-display text-2xl text-text outline-none focus-visible:outline-2"
        >
          {{ quote.number
          }}<template v-if="showVersionTag">
            · {{ t("quotes.version", { n: version.version }) }}</template
          >
        </h1>
        <QuoteStatusBadge :state="state" />
      </div>
      <p v-if="sentOn" class="num text-sm text-muted">
        {{ t("quotes.detail.sentOn", { date: sentOn }) }}
        <template v-if="validUntil">
          · {{ t("quotes.detail.validUntil", { date: validUntil }) }}</template
        >
      </p>
      <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ live }}</p>
    </header>

    <BaseAlert v-if="quotes.readOnly" tone="info" :title="t('quotes.readOnly')" quiet />
    <BaseAlert v-if="avisoDescartada" tone="success" :title="t('quotes.discardVersion.done')" />
    <BaseAlert v-if="failure" tone="danger" :title="failure" />
    <BaseAlert
      v-if="superseded"
      tone="info"
      quiet
      :title="t('quotes.versions.viewing', { n: version.version, m: quote.in_force_version ?? '' })"
    >
      <RouterLink
        :to="{ name: 'quote-version', params: { id: quote.id, n: quote.in_force_version ?? 1 } }"
        class="focus-ring inline-flex min-h-11 items-center font-semibold"
      >
        {{ t("quotes.versions.goCurrent") }}
      </RouterLink>
    </BaseAlert>

    <section class="flex flex-col gap-1">
      <p class="break-words text-lg font-semibold text-text" data-testid="customer-name">
        {{ quote.customer.name }}
      </p>
      <p v-if="version.subject" class="break-words text-text">{{ version.subject }}</p>
      <p class="text-text">{{ recipient }}</p>
    </section>

    <section aria-labelledby="detail-lines" class="flex flex-col gap-2">
      <h2 id="detail-lines" class="font-display text-xl text-text">
        {{ t("quotes.lines.title") }}
      </h2>
      <AmountTable :rows="rows" :caption="t('quotes.lines.caption')">
        <template #origin="{ row }">
          <PriceOrigin
            v-if="lineById(row.id)"
            :source="lineById(row.id)!.price_source"
            :replaced="lineById(row.id)!.replaced_proposal"
          />
        </template>
      </AmountTable>
    </section>

    <QuoteTotals :totals="version.totals" />

    <section v-if="version.conditions" class="flex flex-col gap-1">
      <h2 class="font-display text-xl text-text">{{ t("quotes.detail.conditions") }}</h2>
      <p class="whitespace-pre-line break-words text-text">{{ version.conditions }}</p>
    </section>

    <QuoteVersions :quote="quote" />

    <section
      class="flex flex-col gap-3"
      :aria-label="t('quotes.detail.actions')"
      data-testid="actions"
    >
      <template v-if="canDecide">
        <p v-if="hasDraft" id="blocked-reason" class="text-text">
          {{ t("quotes.detail.blockedByDraft") }}
          <RouterLink
            :to="{ name: 'quote', params: { id: quote.id } }"
            class="focus-ring inline-flex min-h-11 items-center font-semibold"
          >
            {{ t("quotes.detail.goDraft") }}
          </RouterLink>
        </p>
        <BaseButton
          write
          size="lg"
          :disabled="hasDraft"
          :aria-describedby="hasDraft ? 'blocked-reason' : undefined"
          @click="sheet = 'accept'"
        >
          {{ t("quotes.detail.accept") }}
        </BaseButton>
        <BaseButton
          write
          variant="secondary"
          :disabled="hasDraft"
          :aria-describedby="hasDraft ? 'blocked-reason' : undefined"
          @click="sheet = 'reject'"
        >
          {{ t("quotes.detail.reject") }}
        </BaseButton>
      </template>

      <template v-if="canModify">
        <LinkButton
          v-if="hasDraft"
          :to="{ name: 'quote', params: { id: quote.id } }"
          variant="secondary"
        >
          {{ t("quotes.detail.continueVersion", { n: draftVersion }) }}
        </LinkButton>
        <template v-else>
          <BaseButton
            write
            variant="secondary"
            :loading="busy"
            aria-describedby="modify-help"
            @click="run('revise')"
          >
            {{ t("quotes.detail.modify") }}
          </BaseButton>
          <p id="modify-help" class="text-sm text-muted">{{ t("quotes.detail.modifyHelp") }}</p>
        </template>
      </template>

      <BaseButton v-if="duplicateIsPrimary" size="lg" @click="sheet = 'duplicate'">
        {{ t("quotes.detail.duplicate") }}
      </BaseButton>
      <LinkButton
        v-if="canInvoice"
        size="lg"
        :to="{ name: 'quote-billing', params: { id: quote.id } }"
        data-testid="invoice-quote"
      >
        {{ t("quotes.detail.invoice") }}
      </LinkButton>
      <LinkButton
        v-else-if="showBilling"
        variant="secondary"
        :to="{ name: 'quote-billing', params: { id: quote.id } }"
      >
        {{ t("quotes.detail.billing") }}
      </LinkButton>
      <LinkButton
        :to="pdfRoute"
        :variant="canDecide || duplicateIsPrimary || canInvoice ? 'secondary' : 'primary'"
        :size="canDecide || duplicateIsPrimary || canInvoice ? 'md' : 'lg'"
      >
        {{ t("quotes.pdf.view") }}
      </LinkButton>
      <BaseButton
        variant="secondary"
        :loading="pdfMode === 'download'"
        @click="deliver('download')"
      >
        {{ t("quotes.pdf.download") }}
      </BaseButton>
      <BaseButton
        v-if="canShare"
        variant="secondary"
        :loading="pdfMode === 'share'"
        @click="deliver('share')"
      >
        {{ t("quotes.pdf.share") }}
      </BaseButton>
      <DeliveryNotice :notice="pdf.notice.value" @share="deliver('share')" />
      <BaseAlert
        v-if="pdf.state.value === 'error' || pdf.state.value === 'offline'"
        tone="danger"
        :title="pdf.state.value === 'offline' ? t('common.offline') : t('quotes.pdf.error.title')"
      >
        {{ t("quotes.pdf.error.body") }}
      </BaseAlert>
    </section>

    <ConfirmSheet
      v-if="sheet === 'accept'"
      write
      :title="t('quotes.accept.title')"
      :body="t('quotes.accept.body', { customer: quote.customer.name, number: quote.number })"
      :confirm-label="t('quotes.accept.confirm')"
      :cancel-label="t('quotes.reject.cancel')"
      :loading="busy"
      @confirm="run('accept')"
      @cancel="sheet = null"
    />
    <ConfirmSheet
      v-if="sheet === 'reject'"
      write
      :title="t('quotes.reject.title')"
      :body="t('quotes.reject.body', { number: quote.number })"
      :confirm-label="t('quotes.reject.confirm')"
      :cancel-label="t('quotes.reject.cancel')"
      :loading="busy"
      @confirm="run('reject')"
      @cancel="sheet = null"
    />
    <DuplicateSheet
      v-if="sheet === 'duplicate'"
      :quote="quote"
      @done="onDuplicated"
      @cancel="sheet = null"
    />
  </main>
</template>
