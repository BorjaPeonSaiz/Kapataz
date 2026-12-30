<script setup lang="ts">
// Visor del PDF original (docs/05 §4.1 y §7). Una página a la vez, en un canvas: no hay capa de
// texto, de anotaciones ni de enlaces, porque el contenido del PDF es dato no confiable.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
  ANNOTATIONS_DISABLED,
  closePdf,
  highlightBox,
  openPdf,
  type PDFDocumentProxy,
} from "./pdf";
import type { PdfMark } from "./marks";

const props = defineProps<{
  /** El PDF original, ya descargado con las credenciales de la sesión. */
  file: Blob;
  /** Cajas de campos dudosos (FieldLocation); no siempre existen. */
  marks?: PdfMark[];
  /** Nombre accesible del visor; por defecto, «Documento original». */
  label?: string;
  /** Nombre del fichero si no se puede pintar y se ofrece la descarga. */
  downloadName?: string;
  /** Sin descarga de respaldo: el borrador de una factura solo se ve (E6). */
  noDownload?: boolean;
}>();
const page = defineModel<number>("page", { default: 1 });
const emit = defineEmits<{ loaded: [pages: number]; error: [] }>();

const { t } = useI18n();
const name = computed(() => props.label ?? t("documents.pdf.region"));

const state = ref<"loading" | "ready" | "error">("loading");
const total = ref(0);
// 1 = ajustado al ancho del contenedor.
const zoom = ref(1);
const fitScale = ref(1);
const size = ref({ width: 0, height: 0 });
const region = ref<HTMLElement | null>(null);
const canvas = ref<HTMLCanvasElement | null>(null);
const doc = shallowRef<PDFDocumentProxy | null>(null);
const announce = ref("");
const downloadUrl = ref("");

const scale = computed(() => fitScale.value * zoom.value);
const pageMarks = computed(() => (props.marks ?? []).filter((m) => m.location.page === page.value));

let generation = 0;
// Ancho útil con el que se calculó fitScale por última vez.
let fitWidth = 0;
let observer: ResizeObserver | null = null;
let task: { cancel: () => void } | null = null;

function clampPage(n: number) {
  return Math.min(Math.max(1, n), Math.max(1, total.value));
}

async function renderPage() {
  const current = doc.value;
  const gen = ++generation;
  if (!current) return;
  task?.cancel();
  try {
    const pdfPage = await current.getPage(clampPage(page.value));
    if (gen !== generation) return;
    const base = pdfPage.getViewport({ scale: 1 });
    const width = region.value?.clientWidth ?? 0;
    fitWidth = width;
    fitScale.value = width > 0 ? width / base.width : 1;
    const viewport = pdfPage.getViewport({ scale: scale.value });
    size.value = { width: viewport.width, height: viewport.height };
    await nextTick();
    // Un render obsoleto no debe borrar ni pintar el canvas del vigente.
    if (gen !== generation) return;
    const el = canvas.value;
    if (!el) return;
    const ratio = globalThis.devicePixelRatio || 1;
    el.width = Math.floor(viewport.width * ratio);
    el.height = Math.floor(viewport.height * ratio);
    const running = pdfPage.render({
      canvas: el,
      viewport,
      annotationMode: ANNOTATIONS_DISABLED,
      transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0],
    });
    task = running;
    await running.promise;
  } catch {
    // Un render cancelado por un cambio de página o de zoom no es un error.
    if (gen === generation && state.value === "ready" && !doc.value?.loadingTask?.destroyed) {
      state.value = "error";
    }
  }
}

async function load() {
  const gen = ++generation;
  state.value = "loading";
  const previous = doc.value;
  doc.value = null;
  closePdf(previous);
  try {
    const loaded = await openPdf(await props.file.arrayBuffer());
    if (gen !== generation) {
      closePdf(loaded);
      return;
    }
    doc.value = loaded;
    total.value = loaded.numPages;
    page.value = clampPage(page.value);
    state.value = "ready";
    emit("loaded", loaded.numPages);
    await nextTick();
    await renderPage();
  } catch {
    if (gen !== generation) return;
    state.value = "error";
    emit("error");
  }
}

function go(n: number) {
  const next = clampPage(n);
  if (next === page.value) return;
  page.value = next;
  announce.value = t("documents.pdf.page", { page: next, total: total.value });
}
function setZoom(z: number) {
  zoom.value = Math.min(3, Math.max(0.5, z));
}

onMounted(() => {
  void load();
  if (typeof ResizeObserver !== "undefined" && region.value) {
    observer = new ResizeObserver(() => {
      // Solo un cambio del ancho útil repinta; uno solo de alto (p. ej. la barra de scroll) no.
      if (state.value === "ready" && (region.value?.clientWidth ?? 0) !== fitWidth) {
        void renderPage();
      }
    });
    observer.observe(region.value);
  }
});
onBeforeUnmount(() => {
  generation++;
  observer?.disconnect();
  closePdf(doc.value);
  if (downloadUrl.value) URL.revokeObjectURL(downloadUrl.value);
});
watch(
  () => props.file,
  () => void load(),
);
watch([page, zoom], () => {
  if (state.value === "ready") void renderPage();
});
watch(state, (s) => {
  if (
    s === "error" &&
    !props.noDownload &&
    !downloadUrl.value &&
    typeof URL.createObjectURL === "function"
  ) {
    downloadUrl.value = URL.createObjectURL(props.file);
  }
});
</script>

<template>
  <div class="flex w-full flex-col gap-2" :aria-busy="state === 'loading'">
    <div v-if="state === 'loading'">
      <div
        class="aspect-[210/297] w-full animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
      <p class="sr-only" role="status">{{ t("documents.pdf.loading") }}</p>
    </div>

    <div v-else-if="state === 'error'" class="py-8 text-center" role="alert">
      <p class="text-danger">{{ t("documents.pdf.error") }}</p>
      <a
        v-if="downloadUrl"
        :href="downloadUrl"
        :download="downloadName ?? 'documento.pdf'"
        class="focus-ring inline-flex min-h-[44px] items-center text-primary underline"
      >
        {{ t("documents.pdf.download") }}
      </a>
    </div>

    <template v-else>
      <div class="flex flex-wrap items-center gap-2" role="toolbar" :aria-label="name">
        <button
          type="button"
          class="focus-ring min-h-[44px] min-w-[44px] rounded-sm border-2 border-border-strong px-3 text-text disabled:opacity-50"
          :aria-label="t('documents.pdf.prev')"
          :disabled="page <= 1"
          @click="go(page - 1)"
        >
          ‹
        </button>
        <span class="text-sm text-text" data-testid="pdf-page">
          {{ t("documents.pdf.page", { page, total }) }}
        </span>
        <button
          type="button"
          class="focus-ring min-h-[44px] min-w-[44px] rounded-sm border-2 border-border-strong px-3 text-text disabled:opacity-50"
          :aria-label="t('documents.pdf.next')"
          :disabled="page >= total"
          @click="go(page + 1)"
        >
          ›
        </button>
        <button
          type="button"
          class="focus-ring min-h-[44px] rounded-sm border-2 border-border-strong px-3 text-text"
          @click="setZoom(zoom - 0.25)"
        >
          {{ t("documents.pdf.zoomOut") }}
        </button>
        <button
          type="button"
          class="focus-ring min-h-[44px] rounded-sm border-2 border-border-strong px-3 text-text"
          @click="setZoom(zoom + 0.25)"
        >
          {{ t("documents.pdf.zoomIn") }}
        </button>
        <button
          type="button"
          class="focus-ring min-h-[44px] rounded-sm border-2 border-border-strong px-3 text-text disabled:opacity-50"
          :disabled="zoom === 1"
          @click="setZoom(1)"
        >
          {{ t("documents.pdf.fit") }}
        </button>
      </div>
      <p class="sr-only" role="status" aria-live="polite">{{ announce }}</p>
    </template>

    <!-- El contenedor existe siempre: ResizeObserver y el ancho de ajuste salen de él. -->
    <div
      ref="region"
      role="region"
      tabindex="0"
      :aria-label="name"
      class="focus-ring max-h-[75vh] w-full overflow-auto [scrollbar-gutter:stable]"
      :class="state === 'ready' ? '' : 'hidden'"
    >
      <div
        class="relative mx-auto border border-border bg-surface shadow-1"
        :style="{ width: `${size.width}px`, height: `${size.height}px` }"
      >
        <canvas
          ref="canvas"
          class="block h-full w-full"
          role="img"
          :aria-label="
            label
              ? `${label}. ${t('documents.pdf.page', { page, total })}`
              : t('documents.pdf.pageImage', { page, total })
          "
        />
        <div
          v-for="m in pageMarks"
          :key="m.key"
          aria-hidden="true"
          data-testid="pdf-mark"
          :data-active="m.active"
          class="pointer-events-none absolute rounded-sm forced-colors:border-[CanvasText] forced-colors:bg-transparent"
          :class="
            m.active
              ? 'border-4 border-solid border-mark-active bg-mark-bg'
              : 'border-[3px] border-dashed border-mark bg-mark-bg'
          "
          :style="highlightBox(m.location, scale, 4)"
        >
          <span
            class="absolute -top-3 left-0 rounded-full px-1.5 text-xs text-on-primary"
            :class="m.active ? 'bg-mark-active' : 'bg-mark'"
          >
            {{ m.n }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>
