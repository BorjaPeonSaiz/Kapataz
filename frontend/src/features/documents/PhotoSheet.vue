<script setup lang="ts">
// Hoja de fotos (docs/10 §3.2, RF-IN-01, RF-IN-10): las hojas de un documento, en orden, antes de
// subirlas juntas. Con la primera foto de la cuenta, antes sale el aviso del papel (§3.1).
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteLeave } from "vue-router";
import BaseButton from "@/components/base/BaseButton.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { leaveQuestion } from "@/components/editor/leaveQuestion";
import { aiNoticeStale } from "@/api/aiNotice";
import { PROBLEM } from "@/api/problem";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useSessionStore } from "@/stores/session";
import { getPhotoNotice, uploadPhotos, type UploadResult } from "./api";
import PhotoInput from "./PhotoInput.vue";
import { isPhoto, MAX_PHOTOS, shrinkPhoto } from "./photos";
import { useUploadRetry } from "./uploadRetry";

export type PhotoRejection = "photoNotAllowed" | "photoTooLarge" | "tooManyPhotos";

const props = defineProps<{ photos: File[] }>();
const emit = defineEmits<{
  uploaded: [result: UploadResult];
  /** El servidor no admite estas fotos: repetir la subida no serviría. */
  rejected: [reason: PhotoRejection];
  readOnly: [];
  close: [];
}>();

const { t } = useI18n();

/** Una hoja; sin `file` mientras se reduce. */
type Sheet = { id: number; file: File | null; url: string };
const sheets = ref<Sheet[]>([]);
// Con `ai`, o si el aviso ha cambiado, la hoja del aviso de IA (App.vue) ocupa el sitio de esta:
// nunca hay dos diálogos. Las fotos siguen aquí.
const mode = ref<"photos" | "discard" | "notice" | "ai">("photos");
const aiNotice = useAiNoticeStore();
const uploading = ref(false);
const waiting = ref(false);
const sendWhenFree = useUploadRetry((w) => (waiting.value = w));
const error = ref("");
const notAdded = ref("");
const announcement = ref("");
const list = ref<HTMLElement | null>(null);
const input = ref<InstanceType<typeof PhotoInput> | null>(null);
const addButton = ref<InstanceType<typeof BaseButton> | null>(null);
let nextId = 0;
let closed = false;

const total = computed(() => sheets.value.length);
const preparing = computed(() => sheets.value.some((s) => !s.file));
const canAdd = computed(() => total.value < MAX_PHOTOS && !uploading.value);

// El aviso del papel sale una vez por cuenta (C2). Si no se puede saber, sale.
let noticeSeen = false;
const noticePending = getPhotoNotice()
  .then((r) => !r.ok || r.data.pending)
  .catch(() => true);

async function add(files: File[]) {
  error.value = "";
  notAdded.value = "";
  const photos = files.filter(isPhoto);
  const room = MAX_PHOTOS - total.value;
  if (photos.length < files.length) notAdded.value = t("documents.photos.notAPhoto");
  if (photos.length > room) notAdded.value = t("documents.photos.tooMany", { max: MAX_PHOTOS });
  const added = photos.slice(0, Math.max(0, room)).map((file) => ({ id: nextId++, file }));
  sheets.value.push(...added.map(({ id }) => ({ id, file: null, url: "" })));
  await nextTick();
  // Con la última hoja desaparece «Añadir hoja»: el foco no puede quedarse fuera del diálogo.
  if (document.activeElement === document.body && total.value === MAX_PHOTOS) {
    buttonOf(sheets.value[MAX_PHOTOS - 1]!.id, "remove")?.focus();
  }
  // De una en una: cinco fotos de cámara abiertas a la vez agotan la memoria de un móvil.
  for (const { id, file } of added) {
    const small = await shrinkPhoto(file);
    const sheet = sheets.value.find((s) => s.id === id);
    if (closed || !sheet) continue;
    if (small) {
      sheet.file = small;
      sheet.url = URL.createObjectURL(small);
    } else {
      sheets.value = sheets.value.filter((s) => s.id !== id);
      notAdded.value = t("documents.photos.cannotOpen");
    }
  }
}

const buttonOf = (id: number, action: string) =>
  list.value?.querySelector<HTMLElement>(`[data-sheet="${id}"] [data-action="${action}"]`);

async function move(index: number, step: -1 | 1) {
  const to = index + step;
  if (uploading.value || to < 0 || to >= total.value) return;
  const [sheet] = sheets.value.splice(index, 1);
  sheets.value.splice(to, 0, sheet!);
  announcement.value = t("documents.photos.moved", { from: index + 1, to: to + 1 });
  // Al mover el elemento, el navegador le quita el foco.
  await nextTick();
  buttonOf(sheet!.id, step < 0 ? "before" : "after")?.focus();
}

async function remove(index: number) {
  if (uploading.value) return;
  const [sheet] = sheets.value.splice(index, 1);
  if (sheet?.url) URL.revokeObjectURL(sheet.url);
  notAdded.value = "";
  announcement.value = t("documents.photos.removed", { n: index + 1 });
  await nextTick();
  const next = sheets.value[Math.min(index, total.value - 1)];
  const target = next ? buttonOf(next.id, "remove") : (addButton.value?.$el as HTMLElement);
  target?.focus();
}

const REJECTIONS: Record<string, PhotoRejection> = {
  [PROBLEM.photoNotAllowed]: "photoNotAllowed",
  [PROBLEM.photoTooLarge]: "photoTooLarge",
  [PROBLEM.tooLarge]: "photoTooLarge",
  [PROBLEM.tooManyPhotos]: "tooManyPhotos",
};

async function upload() {
  if (uploading.value || preparing.value || total.value === 0) return;
  error.value = "";
  uploading.value = true;
  try {
    if (aiNotice.pending) {
      mode.value = "ai";
      const accepted = await aiNotice.ensure();
      mode.value = "photos";
      if (!accepted) return;
    }
    if (!noticeSeen && (await noticePending)) {
      mode.value = "notice";
      return;
    }
    const files = sheets.value.map((s) => s.file!);
    const r = await sendWhenFree(() => uploadPhotos(files));
    if (r.ok) emit("uploaded", r.data);
    else if (r.type === PROBLEM.subscriptionInactive) emit("readOnly");
    else if (r.type && REJECTIONS[r.type]) emit("rejected", REJECTIONS[r.type]!);
    else if (r.type === PROBLEM.tooManyRequests) error.value = t("documents.photos.busy");
    else error.value = t("documents.photos.failed");
  } catch {
    // La hoja no se cierra: las fotos solo están aquí.
    error.value = t("documents.photos.offline");
  } finally {
    uploading.value = false;
    waiting.value = false;
  }
}
function acceptNotice() {
  noticeSeen = true;
  mode.value = "photos";
  void upload();
}

function cancel() {
  if (total.value === 0) emit("close");
  else mode.value = "discard";
}

// En el móvil, «atrás» es la forma habitual de cerrar una hoja: con fotos hechas también pregunta.
// Mientras se suben no sale, como «Cancelar»: si la subida falla, las fotos solo están aquí.
const session = useSessionStore();
const question = leaveQuestion(() => {
  mode.value = "discard";
});
onBeforeRouteLeave(() => {
  if (closed || total.value === 0 || !session.user) return true;
  if (uploading.value) return false;
  return question.ask();
});
function answerDiscard(discard: boolean) {
  if (!discard) mode.value = "photos";
  const navigating = question.answer(discard);
  if (discard && !navigating) emit("close");
}

onMounted(() => void add(props.photos));
onBeforeUnmount(() => {
  closed = true;
  for (const s of sheets.value) if (s.url) URL.revokeObjectURL(s.url);
});

const ICON =
  "focus-ring inline-flex h-11 min-w-11 items-center justify-center rounded-md border border-border-strong text-text aria-disabled:cursor-not-allowed aria-disabled:opacity-40";
</script>

<template>
  <ConfirmSheet
    v-if="mode === 'discard'"
    key="discard"
    danger
    :title="t('documents.photos.discard.title', { count: total }, total)"
    :body="t('documents.photos.discard.body')"
    :confirm-label="t('documents.photos.discard.confirm')"
    :cancel-label="t('documents.photos.discard.cancel')"
    @confirm="answerDiscard(true)"
    @cancel="answerDiscard(false)"
  />
  <ConfirmSheet
    v-else-if="mode === 'notice'"
    key="notice"
    :title="t('documents.photos.paper.title')"
    :body="t('documents.photos.paper.body')"
    :confirm-label="t('documents.photos.paper.confirm')"
    :cancel-label="t('documents.photos.paper.cancel')"
    @confirm="acceptNotice"
    @cancel="mode = 'photos'"
  />
  <ConfirmSheet
    v-else-if="mode === 'photos' && !aiNoticeStale"
    key="photos"
    write
    :title="t('documents.photos.title', { n: total, max: MAX_PHOTOS })"
    :confirm-label="t('documents.photos.upload')"
    :cancel-label="t('documents.photos.cancel')"
    :loading="uploading"
    :confirm-disabled="total === 0 || preparing"
    :disabled-reason="total === 0 ? t('documents.photos.needOne') : t('documents.photos.preparing')"
    @confirm="upload"
    @cancel="cancel"
  >
    <div class="flex flex-col gap-3">
      <p class="sr-only" role="status" aria-live="polite">{{ announcement }}</p>
      <ol v-if="total" ref="list" class="grid grid-cols-2 gap-3" data-testid="photo-sheets">
        <li
          v-for="(s, i) in sheets"
          :key="s.id"
          :data-sheet="s.id"
          class="flex flex-col gap-1 rounded-md border border-border p-2"
        >
          <img
            v-if="s.url"
            :src="s.url"
            :alt="t('documents.photos.alt', { n: i + 1, total })"
            class="h-32 w-full rounded bg-surface-alt object-contain"
          />
          <div
            v-else
            class="h-32 animate-pulse rounded bg-surface-alt motion-reduce:animate-none"
            data-testid="photo-skeleton"
          />
          <p class="text-center text-sm text-muted" aria-hidden="true">{{ i + 1 }}</p>
          <div class="flex justify-between gap-1">
            <button
              type="button"
              data-action="before"
              :class="ICON"
              :aria-label="t('documents.photos.before', { n: i + 1 })"
              :aria-disabled="i === 0 || uploading || undefined"
              @click="move(i, -1)"
            >
              <span aria-hidden="true">←</span>
            </button>
            <button
              type="button"
              data-action="after"
              :class="ICON"
              :aria-label="t('documents.photos.after', { n: i + 1 })"
              :aria-disabled="i === total - 1 || uploading || undefined"
              @click="move(i, 1)"
            >
              <span aria-hidden="true">→</span>
            </button>
            <button
              type="button"
              data-action="remove"
              :class="ICON"
              :aria-label="t('documents.photos.remove', { n: i + 1 })"
              :aria-disabled="uploading || undefined"
              @click="remove(i)"
            >
              <span aria-hidden="true">✕</span>
            </button>
          </div>
        </li>
      </ol>
      <PhotoInput ref="input" @photos="add" />
      <BaseButton
        v-if="total < MAX_PHOTOS"
        ref="addButton"
        variant="secondary"
        :disabled="!canAdd"
        data-testid="add-photo"
        @click="input?.open()"
      >
        {{ t("documents.photos.add") }}
      </BaseButton>
      <p v-else class="text-sm text-muted">{{ t("documents.photos.full", { max: MAX_PHOTOS }) }}</p>
      <p v-if="notAdded" role="alert" class="text-danger">{{ notAdded }}</p>
      <p class="text-sm text-text">{{ t("documents.photos.advice") }}</p>
      <p class="text-sm text-muted">{{ t("documents.photos.onlyHere") }}</p>
      <p v-if="uploading" role="status" class="text-sm text-text">
        {{ waiting ? t("documents.upload.busy.waiting") : t("documents.photos.uploading") }}
      </p>
      <p v-if="error" role="alert" class="text-danger">{{ error }}</p>
    </div>
  </ConfirmSheet>
</template>
