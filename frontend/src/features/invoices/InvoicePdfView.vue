<script setup lang="ts">
// /facturas/:id/pdf: el PDF lo genera el servidor (fase 2.5). El de una emitida se comparte o se
// descarga; el de un borrador solo se ve, con su marca, y sin botones (E6, docs/08 §17). Con
// `?compartir=1` llega desde «Compartir PDF»: el menú del sistema pide un toque, así que solo se
// lleva el foco a ese botón cuando el PDF está listo.
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import PdfViewer from "@/features/documents/PdfViewer.vue";
import DeliveryNotice from "@/features/quotes/DeliveryNotice.vue";
import { canSharePdf, usePdfDelivery, type DeliveryMode } from "@/features/quotes/usePdfDelivery";
import { getInvoicePdf } from "./api";
import InvoiceStateAlerts from "./InvoiceStateAlerts.vue";
import { useLoadInvoice } from "./useLoadInvoice";

const { t } = useI18n();
const route = useRoute();
const { invoice, state, load } = useLoadInvoice();
const pdf = usePdfDelivery((id) => getInvoicePdf(id));
const { blob, notice } = pdf;
const pdfState = pdf.state;

const id = computed(() => String(route.params.id));
const sharable = canSharePdf();
const page = ref(1);
const shareButton = ref<InstanceType<typeof BaseButton> | null>(null);

const issued = computed(() => invoice.value?.status === "issued");
const filename = computed(() => (invoice.value?.number ? `${invoice.value.number}.pdf` : ""));

async function reload() {
  page.value = 1;
  pdf.reset();
  await load(id.value);
  if (state.value !== "ready") return;
  const ready = await pdf.load(id.value);
  if (ready && issued.value && sharable && route.query.compartir === "1") {
    await nextTick();
    (shareButton.value?.$el as HTMLElement | undefined)?.focus();
  }
}
watch(id, () => void reload(), { immediate: true });

async function deliver(mode: DeliveryMode) {
  if (!issued.value || pdfState.value !== "ready") return;
  await pdf.deliver(mode, filename.value);
}
</script>

<template>
  <InvoiceStateAlerts
    v-if="state !== 'ready' || !invoice"
    :state="state === 'ready' ? 'loading' : state"
    :title="t('invoices.stateTitle.pdf')"
    @retry="reload"
  />
  <main v-else id="contenido" class="mx-auto flex max-w-column flex-col gap-3 p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="{ name: 'invoice', params: { id } }"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ t("invoices.pdf.back") }}
      </RouterLink>
      <h1 class="font-display text-2xl text-text">
        <template v-if="issued">
          {{ t("invoices.pdf.title") }}
          <span class="num whitespace-nowrap">{{ invoice.number }}</span>
        </template>
        <template v-else>{{ t("invoices.pdf.titleDraft") }}</template>
      </h1>
    </header>

    <BaseAlert v-if="!issued" tone="info" :title="t('invoices.pdf.draftNote')" quiet />
    <DeliveryNotice v-if="issued" :notice="notice" @share="deliver('share')" />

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
          <p class="sr-only" role="status">{{ t("invoices.pdf.loading") }}</p>
        </div>
        <BaseAlert
          v-else-if="pdfState !== 'ready' || !blob"
          :tone="pdfState === 'offline' ? 'warning' : 'danger'"
          :title="t(pdfState === 'offline' ? 'common.offline' : 'invoices.pdf.error.title')"
        >
          {{ t("invoices.pdf.error.body") }}
          <template #actions>
            <BaseButton variant="secondary" @click="pdf.load(id)">
              {{ t("invoices.pdf.error.retry") }}
            </BaseButton>
          </template>
        </BaseAlert>
        <PdfViewer
          v-else
          v-model:page="page"
          :file="blob"
          :label="t('invoices.pdf.region')"
          :download-name="filename"
          :no-download="!issued"
        />
        <p v-if="issued" class="text-sm text-muted">{{ t("invoices.pdf.imageNote") }}</p>
      </div>

      <StickyBar
        v-if="issued"
        :label="t('invoices.pdf.actions')"
        class="lg:sticky lg:top-below-notices"
      >
        <div class="flex w-full flex-wrap gap-2 lg:flex-col" data-testid="pdf-actions">
          <BaseButton
            v-if="sharable"
            ref="shareButton"
            size="lg"
            class="flex-1"
            :disabled="pdfState !== 'ready'"
            @click="deliver('share')"
          >
            {{ t("invoices.pdf.share") }}
          </BaseButton>
          <BaseButton
            size="lg"
            class="flex-1"
            :variant="sharable ? 'secondary' : 'primary'"
            :disabled="pdfState !== 'ready'"
            @click="deliver('download')"
          >
            {{ t("invoices.pdf.download") }}
          </BaseButton>
        </div>
      </StickyBar>
    </div>
  </main>
</template>
