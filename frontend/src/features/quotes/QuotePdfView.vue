<script setup lang="ts">
// /presupuestos/:id/pdf: vista previa del PDF, compartir y descargar (docs/07 §6). El PDF lo
// genera el servidor y se pide con la sesión. Un borrador pasa a «Enviado» al confirmar la hoja,
// antes de abrir el menú de compartir; en el resto de estados no cambia nada.
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { problemMessageKey, PROBLEM } from "@/api/problem";
import type { MissingItem } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import PdfViewer from "@/features/documents/PdfViewer.vue";
import { suggestInstall } from "@/features/pwa/install";
import { useQuotesStore } from "@/stores/quotes";
import { getSendSummary, quoteAction, type QuoteSendSummary } from "./api";
import DeliveryNotice from "./DeliveryNotice.vue";
import MissingDataPanel from "./MissingDataPanel.vue";
import QuoteStateAlerts from "./QuoteStateAlerts.vue";
import QuoteStatusBadge from "./QuoteStatusBadge.vue";
import SendQuoteSheet from "./SendQuoteSheet.vue";
import { versionDisplayState, type DisplayState } from "./status";
import { useLoadQuote } from "./useLoadQuote";
import { canSharePdf, pdfFilename, usePdfDelivery, type DeliveryMode } from "./usePdfDelivery";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const quotes = useQuotesStore();
const { quote, version, state, load } = useLoadQuote();
const { blob, state: pdfState, notice, load: loadPdf, deliver } = usePdfDelivery();

const id = computed(() => String(route.params.id));
const asked = computed(() => {
  const n = Number(route.query.version);
  return Number.isInteger(n) && n > 0 ? n : undefined;
});

const sharable = canSharePdf();
const page = ref(1);
const summary = ref<QuoteSendSummary | null>(null);
const mode = ref<DeliveryMode>("download");
const missing = ref<MissingItem[]>([]);
const failure = ref("");
const changed = ref(false);
const asking = ref(false);
const sending = ref(false);
const justSent = ref(false);
const live = ref("");

const isDraft = computed(() => version.value?.state === "draft");
// Con la suscripción terminada no se envía, pero se puede descargar el borrador con su marca.
const mustSend = computed(() => isDraft.value && !quotes.readOnly);
const badge = computed<DisplayState>(() => {
  if (!quote.value || !version.value) return "draft";
  return versionDisplayState(quote.value, version.value);
});
const back = computed(() =>
  quote.value && version.value && version.value.version !== quote.value.current_version.version
    ? { name: "quote-version", params: { id: id.value, n: version.value.version } }
    : { name: "quote", params: { id: id.value } },
);
const filename = computed(() =>
  quote.value && version.value ? pdfFilename(quote.value.number, version.value.version) : "",
);

async function reload() {
  failure.value = "";
  changed.value = false;
  missing.value = [];
  notice.value = null;
  justSent.value = false;
  page.value = 1;
  await load(id.value, asked.value);
  if (state.value === "ready") await preview();
}
const preview = () => loadPdf(id.value, version.value?.version);
watch([id, asked], () => void reload(), { immediate: true });

/** Pulsar «Compartir PDF» o «Descargar PDF». Un borrador pide antes confirmación. */
async function start(next: DeliveryMode) {
  if (asking.value || sending.value || pdfState.value !== "ready") return;
  failure.value = "";
  if (!mustSend.value) {
    await deliver(next, filename.value);
    return;
  }
  mode.value = next;
  asking.value = true;
  const r = quotes.observe(await getSendSummary(id.value));
  asking.value = false;
  if (!r.ok) {
    failure.value = t("quotes.send.failed");
    return;
  }
  // Si se ha cambiado en otro sitio, lo que se ve aquí ya no es lo que se enviaría.
  if (r.data.lock_version !== quote.value?.lock_version) {
    changed.value = true;
    return;
  }
  missing.value = r.data.missing;
  if (!missing.value.length) summary.value = r.data;
}

async function send() {
  const current = quote.value;
  if (!current || sending.value) return;
  sending.value = true;
  const r = quotes.observe(await quoteAction(current.id, "send", current.lock_version));
  if (!r.ok) {
    sending.value = false;
    summary.value = null;
    if (r.missing?.length) missing.value = r.missing;
    else if (r.status === 409) changed.value = true;
    else if (r.type === PROBLEM.subscriptionInactive) failure.value = t(problemMessageKey(r));
    else failure.value = t("quotes.send.failed");
    return;
  }
  quote.value = r.data;
  version.value = r.data.current_version;
  justSent.value = true;
  suggestInstall();
  live.value = t("quotes.send.done");
  const ready = await preview();
  sending.value = false;
  summary.value = null;
  if (ready) await deliver(mode.value, filename.value);
}

function complete(item: MissingItem) {
  // «Mis datos» no es del presupuesto: se rellenan allí y, al guardar, se vuelve aquí.
  if (item.field === "issuer") {
    void router.push({ name: "profile", query: { campo: "name", volver: route.fullPath } });
    return;
  }
  const query = item.line_id
    ? { faltan: "1", linea: item.line_id }
    : { faltan: "1", campo: item.field };
  void router.push({ name: "quote", params: { id: id.value }, query });
}
</script>

<template>
  <QuoteStateAlerts
    v-if="state !== 'ready' || !quote || !version"
    :state="state === 'ready' ? 'loading' : state"
    @retry="reload"
  />
  <main v-else id="contenido" class="mx-auto flex max-w-column flex-col gap-3 p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="back"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ t("quotes.pdf.back") }}
      </RouterLink>
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="font-display text-2xl text-text">
          {{ t("quotes.pdf.title") }} <span class="num whitespace-nowrap">{{ quote.number }}</span>
        </h1>
        <QuoteStatusBadge :state="badge" />
      </div>
      <p class="sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="live">
        {{ live }}
      </p>
    </header>

    <BaseAlert v-if="quotes.readOnly" tone="info" :title="t('quotes.readOnly')" quiet />
    <BaseAlert v-if="isDraft" tone="info" :title="t('quotes.pdf.draftNote')" quiet />
    <BaseAlert v-if="changed" tone="danger" :title="t('quotes.conflict.title')">
      <template #actions>
        <BaseButton @click="reload">{{ t("quotes.conflict.reload") }}</BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-if="failure" tone="danger" :title="failure" />
    <DeliveryNotice :notice="notice" :just-sent="justSent" @share="start('share')" />
    <MissingDataPanel :missing="missing" :lines="version.lines" @complete="complete" />

    <div class="lg:grid lg:grid-cols-[1fr_16rem] lg:items-start lg:gap-8">
      <div class="flex min-w-0 flex-col gap-2">
        <div
          v-if="pdfState === 'loading' || pdfState === 'idle'"
          aria-busy="true"
          data-testid="pdf-skeleton"
        >
          <div
            class="aspect-[210/297] w-full animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
          />
          <p class="sr-only" role="status">{{ t("quotes.pdf.loading") }}</p>
        </div>
        <BaseAlert
          v-else-if="pdfState !== 'ready' || !blob"
          :tone="pdfState === 'offline' ? 'warning' : 'danger'"
          :title="t(pdfState === 'offline' ? 'common.offline' : 'quotes.pdf.error.title')"
        >
          {{ t("quotes.pdf.error.body") }}
          <template #actions>
            <BaseButton variant="secondary" @click="preview">{{
              t("quotes.pdf.error.retry")
            }}</BaseButton>
          </template>
        </BaseAlert>
        <PdfViewer
          v-else
          v-model:page="page"
          :file="blob"
          :label="t('quotes.pdf.region')"
          :download-name="filename"
        />
        <p class="text-sm text-muted">{{ t("quotes.pdf.imageNote") }}</p>
      </div>

      <StickyBar :label="t('quotes.pdf.actions')" class="lg:sticky lg:top-below-notices">
        <div class="flex w-full flex-wrap gap-2 lg:flex-col" data-testid="pdf-actions">
          <BaseButton
            v-if="sharable"
            size="lg"
            class="flex-1"
            :loading="asking && mode === 'share'"
            :disabled="pdfState !== 'ready' || changed"
            @click="start('share')"
          >
            {{ t("quotes.pdf.share") }}
          </BaseButton>
          <BaseButton
            size="lg"
            class="flex-1"
            :variant="sharable ? 'secondary' : 'primary'"
            :loading="asking && mode === 'download'"
            :disabled="pdfState !== 'ready' || changed"
            @click="start('download')"
          >
            {{ t("quotes.pdf.download") }}
          </BaseButton>
        </div>
      </StickyBar>
    </div>

    <SendQuoteSheet
      v-if="summary"
      :summary="summary"
      :mode="mode"
      :loading="sending"
      @confirm="send"
      @cancel="sending || (summary = null)"
    />
  </main>
</template>
