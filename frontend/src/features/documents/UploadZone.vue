<script setup lang="ts">
// Zona de subida (RF-IN-01, RF-IN-07, docs/05 §3.1, docs/10 §3): PDF y fotos, con botones o
// soltándolos encima; los PDF van en tandas y las fotos, a su hoja. El resultado por fichero no
// desaparece solo.
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDate } from "@/lib/format";
import { PROBLEM } from "@/api/problem";
import { online } from "@/lib/online";
import { trackUnsaved } from "@/lib/unsavedWork";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useSessionStore } from "@/stores/session";
import { MAX_UPLOAD_FILES, uploadDocuments, type UploadResult } from "./api";
import PhotoInput from "./PhotoInput.vue";
import { isPhoto } from "./photos";
import PhotoSheet, { type PhotoRejection } from "./PhotoSheet.vue";
import { useUploadRetry } from "./uploadRetry";

const props = defineProps<{
  disabled?: boolean;
  /** Fotos hechas en otra pantalla (el chat, «Hacer otra foto»): abren la hoja al entrar. */
  incoming?: File[];
}>();
const emit = defineEmits<{
  /** Ids de los documentos nuevos, para el progreso del lote. */
  uploaded: [ids: string[]];
  readOnly: [];
}>();

const { t } = useI18n();
// En el móvil lo primero es la foto; en el escritorio, el PDF (docs/10 §3.1).
const wide = useMediaQuery("(min-width: 640px)");
const actions = computed(() => (wide.value ? ["pdf", "photo"] : ["photo", "pdf"]) as Action[]);
type Action = "pdf" | "photo";

type Row =
  | { kind: "imported"; name: string }
  | { kind: "duplicate"; name: string; photos: boolean; existingId: string; uploadedAt: string }
  | { kind: "rejected"; name: string; reason: "noPdf" | "tooBig" | "other" | PhotoRejection };

const input = ref<HTMLInputElement | null>(null);
const photoInput = ref<InstanceType<typeof PhotoInput> | null>(null);
/** Fotos con las que se abre la hoja; `null`, cerrada. */
const photos = ref<File[] | null>(props.incoming?.length ? props.incoming : null);
const uploading = ref(false);
const count = ref(0);
const batch = ref({ current: 0, total: 0 });
const rows = ref<Row[]>([]);
const error = ref("");
const waiting = ref(false);

const sendWhenFree = useUploadRetry((w) => (waiting.value = w));
const send = (tanda: File[]) => sendWhenFree(() => uploadDocuments(tanda));
// Sin la sesión de quien las hizo, las fotos no se quedan a la vista.
const session = useSessionStore();
const aiNotice = useAiNoticeStore();
watch(
  () => session.user?.user_id,
  () => {
    photos.value = null;
  },
);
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

/** Apunta el resultado de cada fichero y devuelve los ids de los documentos nuevos. */
function record(result: UploadResult, photos = false): string[] {
  const ids: string[] = [];
  for (const item of result.items) {
    if (item.outcome === "imported") {
      rows.value.push({ kind: "imported", name: item.filename });
      ids.push(item.document.id);
    } else if (item.outcome === "duplicate") {
      rows.value.push({
        kind: "duplicate",
        name: item.filename,
        photos,
        existingId: item.existing_document_id,
        uploadedAt: item.existing_uploaded_at,
      });
    } else {
      rows.value.push({ kind: "rejected", name: item.filename, reason: rejectedType(item.type) });
    }
  }
  return ids;
}

/** Sin aceptar el aviso de IA no se sube nada: un documento subido se lee con Claude. */
async function mayUseAi(): Promise<boolean> {
  if (await aiNotice.ensure()) return true;
  rows.value = [];
  error.value = t("documents.upload.aiDeclined");
  // Si no, el navegador no avisa al volver a elegir el mismo fichero.
  if (input.value) input.value.value = "";
  return false;
}

/** Sin conexión no se sube nada; se dice al soltar los ficheros, que no pasa por los botones. */
function stopOffline(): boolean {
  if (online.value) return false;
  rows.value = [];
  error.value = t("documents.offline");
  if (input.value) input.value.value = "";
  return true;
}

async function handle(list: File[]) {
  if (props.disabled || uploading.value || list.length === 0 || stopOffline()) return;
  if (list.some(isPdf) && !(await mayUseAi())) return;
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
  // Hasta que acabe, no hasta salir de la pantalla: las tandas siguen subiendo.
  const finished = trackUnsaved(() => true);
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
      ids.push(...record(r.data));
    }
  } catch {
    error.value = t("documents.offline");
  } finally {
    finished();
    uploading.value = false;
    waiting.value = false;
    if (input.value) input.value.value = "";
  }
  if (ids.length) emit("uploaded", ids);
}

function onPick(e: Event) {
  void handle(Array.from((e.target as HTMLInputElement).files ?? []));
}
async function onDrop(e: DragEvent) {
  dragging.value = false;
  if (props.disabled || uploading.value || stopOffline()) return;
  const files = Array.from(e.dataTransfer?.files ?? []);
  // Antes de abrir la hoja de las fotos: no salen dos diálogos a la vez.
  if (files.some((f) => isPhoto(f) || isPdf(f)) && !(await mayUseAi())) return;
  // Las fotos soltadas a la vez son un solo documento (docs/10, C1); los PDF, uno cada uno.
  const dropped = files.filter(isPhoto);
  if (dropped.length) openPhotos(dropped);
  void handle(files.filter((f) => !isPhoto(f)));
}

/** Una subida nueva: los resultados de la anterior ya no cuentan. */
function openPhotos(files: File[]) {
  rows.value = [];
  photos.value = files;
}
function onPhotosUploaded(result: UploadResult) {
  photos.value = null;
  error.value = "";
  const ids = record(result, true);
  if (ids.length) emit("uploaded", ids);
}
function onPhotosRejected(reason: PhotoRejection) {
  photos.value = null;
  rows.value.push({ kind: "rejected", name: "", reason });
}
function onReadOnly() {
  photos.value = null;
  emit("readOnly");
}

function rowTitle(r: Row): string {
  if (r.kind === "imported") return t("documents.upload.imported", { name: r.name });
  if (r.kind === "rejected") return t(`documents.upload.rejected.${r.reason}`, { name: r.name });
  const params = { name: r.name, date: formatDate(r.uploadedAt) };
  return r.photos
    ? t("documents.upload.duplicatePhotos", params)
    : t("documents.upload.duplicate", params);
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
      <PhotoInput ref="photoInput" @photos="openPhotos" />
      <div class="flex w-full flex-col justify-center gap-2 sm:w-auto sm:flex-row">
        <BaseButton
          v-for="(action, i) in actions"
          :key="action"
          size="lg"
          :variant="i === 0 ? 'primary' : 'secondary'"
          :loading="uploading && action === 'pdf'"
          :disabled="disabled || uploading"
          :write="action === 'pdf'"
          :data-testid="`upload-${action}`"
          @click="action === 'pdf' ? input?.click() : photoInput?.open()"
        >
          {{ t(`documents.upload.${action}`) }}
        </BaseButton>
      </div>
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
            :title="rowTitle(r)"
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

    <PhotoSheet
      v-if="photos"
      :photos="photos"
      @uploaded="onPhotosUploaded"
      @rejected="onPhotosRejected"
      @read-only="onReadOnly"
      @close="photos = null"
    />
  </section>
</template>
