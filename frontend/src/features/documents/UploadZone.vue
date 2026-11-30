<script setup lang="ts">
// Zona de subida (RF-IN-01, RF-IN-07, docs/05 §3.1): botón + arrastrar y soltar, tandas de 10,
// resultado por fichero que no desaparece solo.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDate } from "@/lib/format";
import { PROBLEM } from "@/api/problem";
import { MAX_UPLOAD_FILES, uploadDocuments } from "./api";

const props = defineProps<{ disabled?: boolean }>();
const emit = defineEmits<{
  /** Ids de los documentos nuevos, para el progreso del lote. */
  uploaded: [ids: string[]];
  readOnly: [];
}>();

const { t } = useI18n();

type Row =
  | { kind: "imported"; name: string }
  | { kind: "duplicate"; name: string; existingId: string; uploadedAt: string }
  | { kind: "rejected"; name: string; reason: "noPdf" | "tooBig" | "other" };

const input = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const count = ref(0);
const batch = ref({ current: 0, total: 0 });
const rows = ref<Row[]>([]);
const error = ref("");
const waiting = ref(false);

// El servidor limita las subidas simultáneas: 429 con `Retry-After`. Se reintenta unas veces.
const MAX_RETRIES = 3;
const DEFAULT_WAIT_S = 30;
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

async function send(tanda: File[]) {
  let r = await uploadDocuments(tanda);
  for (let n = 0; n < MAX_RETRIES && !r.ok && r.type === PROBLEM.tooManyRequests; n++) {
    waiting.value = true;
    await sleep((r.retryAfter ?? DEFAULT_WAIT_S) * 1000);
    waiting.value = false;
    r = await uploadDocuments(tanda);
  }
  return r;
}
const dragging = ref(false);

const summary = computed(() => {
  const n = (k: Row["kind"]) => rows.value.filter((r) => r.kind === k).length;
  return t("documents.upload.summary", {
    imported: n("imported"),
    duplicates: n("duplicate"),
    rejected: n("rejected"),
  });
});

const isPdf = (f: File) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf");
const rejectedType = (type: string | undefined): "noPdf" | "tooBig" | "other" =>
  type === PROBLEM.notAPdf ? "noPdf" : type === PROBLEM.pdfTooLarge ? "tooBig" : "other";

async function handle(list: File[]) {
  if (props.disabled || uploading.value || list.length === 0) return;
  error.value = "";
  rows.value = [];
  const pdfs = list.filter(isPdf);
  for (const f of list.filter((f) => !isPdf(f))) {
    rows.value.push({ kind: "rejected", name: f.name, reason: "noPdf" });
  }
  const tandas: File[][] = [];
  for (let i = 0; i < pdfs.length; i += MAX_UPLOAD_FILES) {
    tandas.push(pdfs.slice(i, i + MAX_UPLOAD_FILES));
  }
  uploading.value = true;
  count.value = pdfs.length;
  const ids: string[] = [];
  try {
    for (const [i, tanda] of tandas.entries()) {
      batch.value = { current: i + 1, total: tandas.length };
      const r = await send(tanda);
      if (!r.ok) {
        if (r.type === PROBLEM.subscriptionInactive) emit("readOnly");
        else if (r.type === PROBLEM.tooManyRequests)
          error.value = t("documents.upload.busy.giveUp");
        else if (r.status === 413) error.value = t("documents.upload.tooMuch");
        else error.value = t("documents.error.network");
        for (const f of tanda) rows.value.push({ kind: "rejected", name: f.name, reason: "other" });
        continue;
      }
      for (const item of r.data.items) {
        if (item.outcome === "imported") {
          rows.value.push({ kind: "imported", name: item.filename });
          ids.push(item.document.id);
        } else if (item.outcome === "duplicate") {
          rows.value.push({
            kind: "duplicate",
            name: item.filename,
            existingId: item.existing_document_id,
            uploadedAt: item.existing_uploaded_at,
          });
        } else {
          rows.value.push({
            kind: "rejected",
            name: item.filename,
            reason: rejectedType(item.type),
          });
        }
      }
    }
  } catch {
    error.value = t("documents.offline");
  } finally {
    uploading.value = false;
    waiting.value = false;
    if (input.value) input.value.value = "";
  }
  if (ids.length) emit("uploaded", ids);
}

function onPick(e: Event) {
  void handle(Array.from((e.target as HTMLInputElement).files ?? []));
}
function onDrop(e: DragEvent) {
  dragging.value = false;
  void handle(Array.from(e.dataTransfer?.files ?? []));
}
</script>

<template>
  <section class="flex flex-col gap-3" :aria-busy="uploading">
    <h2 class="font-display text-lg text-text">{{ t("documents.upload.title") }}</h2>
    <p class="text-sm text-muted" data-testid="ai-notice">{{ t("documents.upload.aiNotice") }}</p>

    <div
      class="flex flex-col items-center gap-2 rounded-lg border-2 border-dashed p-6 text-center"
      :class="dragging ? 'border-primary bg-info-bg' : 'border-border-strong bg-surface'"
      @dragover.prevent="dragging = true"
      @dragleave="dragging = false"
      @drop.prevent="onDrop"
    >
      <p class="hidden text-text sm:block">{{ t("documents.upload.dropHere") }}</p>
      <input
        ref="input"
        type="file"
        accept="application/pdf"
        multiple
        class="sr-only"
        tabindex="-1"
        data-testid="file-input"
        @change="onPick"
      />
      <BaseButton size="lg" :loading="uploading" :disabled="disabled" @click="input?.click()">
        {{ t("documents.upload.choose") }}
      </BaseButton>
      <p class="text-sm text-muted">{{ t("documents.upload.hint") }}</p>
      <p v-if="uploading" role="status" class="text-sm text-text">
        {{ t("documents.upload.uploading", { count }, count) }}
        <span v-if="batch.total > 1">
          {{ t("documents.upload.batch", { current: batch.current, total: batch.total }) }}
        </span>
      </p>
      <p v-if="waiting" role="status" class="text-sm text-text">
        {{ t("documents.upload.busy.waiting") }}
      </p>
    </div>

    <p v-if="error" role="alert" class="text-danger">{{ error }}</p>

    <div v-if="rows.length && !uploading" class="flex flex-col gap-2" data-testid="upload-result">
      <p role="status" class="font-semibold text-text">{{ summary }}</p>
      <ul class="flex flex-col gap-2">
        <li v-for="(r, i) in rows" :key="i">
          <BaseAlert
            :tone="r.kind === 'imported' ? 'success' : r.kind === 'duplicate' ? 'info' : 'danger'"
            :title="
              r.kind === 'imported'
                ? t('documents.upload.imported', { name: r.name })
                : r.kind === 'duplicate'
                  ? t('documents.upload.duplicate', {
                      name: r.name,
                      date: formatDate(r.uploadedAt),
                    })
                  : t(`documents.upload.rejected.${r.reason}`, { name: r.name })
            "
            quiet
          >
            <template v-if="r.kind === 'duplicate'" #actions>
              <RouterLink
                :to="{ name: 'document-review', params: { id: r.existingId } }"
                class="focus-ring inline-flex min-h-[44px] items-center text-primary underline"
              >
                {{ t("documents.upload.duplicateLink") }}
              </RouterLink>
            </template>
          </BaseAlert>
        </li>
      </ul>
      <BaseButton variant="ghost" @click="rows = []">
        {{ t("documents.upload.dismiss") }}
      </BaseButton>
    </div>
  </section>
</template>
