<script setup lang="ts">
// Pantalla «Documentos» (docs/05 §3): subida, filtros, listado con progreso por SSE.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { PROBLEM } from "@/api/problem";
import DemoTryButton from "@/features/demo/DemoTryButton.vue";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useDocumentsStore } from "@/stores/documents";
import { getDocument, type DocumentFilter, type DocumentStatus, type DocumentSummary } from "./api";
import DocumentRow, { type RowAction } from "./DocumentRow.vue";
import { SUPPLIER_KINDS } from "./kinds";
import UploadZone from "./UploadZone.vue";

const { t } = useI18n();
const router = useRouter();
const documents = useDocumentsStore();
const aiNotice = useAiNoticeStore();
// Las fotos hechas en el chat o en «Hacer otra foto» abren aquí su hoja.
const incoming = ref(documents.takePhotos());

type FilterKey = "review" | "processing" | "approved" | "purchases" | "problems" | "excluded";
const FILTERS: Record<FilterKey, DocumentFilter> = {
  review: { status: ["needs_review", "ready"] },
  processing: { status: ["uploaded", "read"] },
  approved: { status: ["approved"] },
  // De un proveedor, en cualquier estado (docs/10 §4).
  purchases: { kind: SUPPLIER_KINDS },
  problems: { status: ["failed", "discarded"] },
  excluded: { status: ["excluded"] },
};
const active = ref<FilterKey>("review");
// RN-12: la marca vive en el store, para que la revisión la herede.
const readOnly = computed(() => documents.readOnly);
const announcement = ref("");
const resultsHeading = ref<HTMLElement | null>(null);
const retrying = ref(false);
let lastAnnounce = 0;

// El lote y los avisos de IA salen del store (SSE y lecturas propias), no de la lista visible:
// con el filtro «Para revisar» la lista no trae los documentos en proceso ni los fallidos.
const IN_PROGRESS = new Set<DocumentStatus>(["uploaded", "read"]);
const batch = computed(() => {
  const all = Object.entries(documents.batch).map(([id, e]) => ({ id, ...e }));
  return { total: all.length, done: all.filter((d) => !IN_PROGRESS.has(d.status)).length, all };
});
const batchRunning = computed(() => batch.value.total > 0 && batch.value.done < batch.value.total);
const batchFinished = computed(() => batch.value.total > 0 && !batchRunning.value);
const isReviewable = (s: DocumentStatus) => s === "needs_review" || s === "ready";
const firstToReview = computed(() => batch.value.all.find((d) => isReviewable(d.status)) ?? null);
const aiFailures = computed(() => Object.entries(documents.aiFailures));
const aiDown = computed(() => aiFailures.value.some(([, f]) => f.failure === "ai_unavailable"));
const aiLimit = computed(() => aiFailures.value.some(([, f]) => f.failure === "ai_limit_reached"));
const retriable = computed(() => aiFailures.value.filter(([, f]) => f.retriable).map(([id]) => id));

// Confirmados desde su tarjeta: la fila se queda, con «Deshacer», aunque ya no sea del filtro.
const confirmed = ref<Record<string, DocumentSummary>>({});
/** Cambiaron mientras se miraba su resumen: solo queda «Revisar». */
const mustReview = ref(new Set<string>());
const rowErrors = ref<Record<string, string>>({});
const acting = ref<string | null>(null);
const rows = computed(() => {
  const kept = Object.values(confirmed.value);
  if (kept.length === 0) return documents.items;
  // El mismo orden que da el servidor: del más reciente al más antiguo.
  return [...documents.items.filter((d) => !confirmed.value[d.id]), ...kept].sort((a, b) =>
    a.uploaded_at === b.uploaded_at
      ? b.id.localeCompare(a.id)
      : Date.parse(b.uploaded_at) - Date.parse(a.uploaded_at),
  );
});
const empty = computed(() => documents.loaded && !documents.problem && rows.value.length === 0);
const emptyText = computed(() => {
  if (active.value === "review") return t("documents.empty.review");
  return t(active.value === "purchases" ? "documents.empty.purchases" : "documents.empty.filter");
});

function say(text: string) {
  // Un único anuncio cada 3 s como mínimo (docs/05 §3.2).
  const now = Date.now();
  if (now - lastAnnounce < 3000) return;
  lastAnnounce = now;
  announcement.value = text;
}

/** Lleva el foco a los resultados, salvo que se haya elegido otro filtro o pasado a otro control. */
async function focusResults(change: Promise<boolean>) {
  const from = document.activeElement;
  const current = await change;
  const now = document.activeElement;
  if (current && (now === from || now === document.body)) resultsHeading.value?.focus();
}
const select = (key: FilterKey) => focusResults(show(key));
let shown = 0;
/** Devuelve si sigue siendo el filtro elegido: mientras carga se puede pulsar otro. */
async function show(key: FilterKey): Promise<boolean> {
  const turn = ++shown;
  active.value = key;
  confirmed.value = {};
  mustReview.value = new Set();
  rowErrors.value = {};
  await documents.setFilter(FILTERS[key]);
  return turn === shown;
}

/** Por defecto «Para revisar»; si no hay nada, «Aprobados» (docs/05 §2). */
async function showDefault(): Promise<boolean> {
  const current = await show("review");
  if (!current || documents.items.length > 0 || documents.problem) return current;
  return show("approved");
}
const clearFilter = () => focusResults(showDefault());

function onUploaded(ids: string[]) {
  documents.trackBatch(ids);
  say(t("documents.progress.started", { count: ids.length }));
  void documents.load();
}

watch(batchFinished, (done) => {
  if (!done) return;
  const count = (f: (s: DocumentStatus) => boolean) =>
    batch.value.all.filter((d) => f(d.status)).length;
  say(
    t("documents.progress.done", {
      review: count(isReviewable),
      discarded: count((s) => s === "discarded"),
      failed: count((s) => s === "failed"),
    }),
  );
});

async function retryPending() {
  if (!(await aiNotice.ensure())) return;
  retrying.value = true;
  try {
    // De uno en uno: no hay ruta de reintento múltiple (P3 aplazada).
    for (const id of retriable.value) {
      const r = await documents.retry(id);
      if (r.ok) documents.trackBatch([id]);
      else if (r.type === PROBLEM.subscriptionInactive) break;
    }
  } finally {
    retrying.value = false;
    void documents.load();
  }
}

/** Relee un documento que ya no es como se enseñó y deja solo «Revisar». */
async function reread(id: string) {
  mustReview.value.add(id);
  const r = await getDocument(id);
  if (r.ok) documents.applyDetail(r.data);
  else void documents.load();
}

async function act(d: DocumentSummary, action: RowAction) {
  if (acting.value) return;
  const quick_extraction_id = d.card?.extraction_id;
  if (action === "confirm" && !quick_extraction_id) {
    // Sin resumen no se ha enseñado nada que confirmar (S9b-34).
    mustReview.value.add(d.id);
    return;
  }
  acting.value = d.id;
  delete rowErrors.value[d.id];
  try {
    const r =
      action === "confirm"
        ? // Ligado a los datos que se enseñan: si son otros, el servidor no lo aprueba (S9b-23).
          await documents.approve(d.id, { quick_extraction_id })
        : action === "undo"
          ? await documents.exclude(d.id)
          : await documents.reopen(d.id);
    if (r.ok) {
      const { status, approved_at, quick_confirm, review_reason_count } = r.data;
      if (action === "reopen") {
        // La fila se queda hasta que el listado la traiga, si es de este filtro.
        await documents.load();
        delete confirmed.value[d.id];
      } else {
        const changes = { status, approved_at, quick_confirm, review_reason_count };
        confirmed.value[d.id] = { ...d, ...changes };
      }
      announcement.value = t(`documents.quick.announce.${action}`, { name: d.filename });
      await nextTick();
      const row = document.querySelector<HTMLElement>(`[data-row="${CSS.escape(d.id)}"]`);
      // El botón pulsado ya no está: el foco pasa a lo que se puede hacer ahora.
      const next = row?.querySelector<HTMLElement>("[data-action=revert], button") ?? row;
      (next ?? resultsHeading.value)?.focus();
    } else if (r.type === PROBLEM.subscriptionInactive) {
      // El store ya ha pasado la pantalla a solo lectura.
    } else if (r.status === 409 || r.status === 404) {
      delete confirmed.value[d.id];
      await reread(d.id);
    } else rowErrors.value[d.id] = t("documents.error.network");
  } catch {
    rowErrors.value[d.id] = t("documents.error.network");
  } finally {
    acting.value = null;
  }
}

function open(id: string) {
  void router.push({ name: "document-review", params: { id } });
}

function onVisible() {
  if (document.visibilityState === "visible" && documents.loaded) void documents.load();
}

onMounted(async () => {
  // `UploadZone` ya las tiene: aquí no se guardan más tiempo (S9b-33).
  incoming.value = [];
  void documents.connect();
  document.addEventListener("visibilitychange", onVisible);
  // El foco no se mueve: no lo ha pedido nadie y puede haber una hoja abierta.
  await showDefault();
  // Lo que ya se está leyendo al entrar forma parte del lote; los fallos de IA, también.
  await documents.syncBatch();
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", onVisible);
  documents.disconnect();
});
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-4xl flex-col gap-4 p-4">
    <h1 class="font-display text-2xl text-text">{{ t("documents.title") }}</h1>

    <BaseAlert v-if="readOnly" tone="info" :title="t('documents.readOnly')" quiet />
    <BaseAlert v-if="aiLimit" tone="warning" :title="t('documents.ai.limit.title')">
      {{ t("documents.ai.limit.body") }}
      <template v-if="retriable.length" #actions>
        <BaseButton write variant="secondary" :loading="retrying" @click="retryPending">
          {{ t("documents.ai.retryAll") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else-if="aiDown" tone="warning" :title="t('documents.ai.unavailable.title')">
      {{ t("documents.ai.unavailable.body") }}
      <template v-if="retriable.length" #actions>
        <BaseButton write variant="secondary" :loading="retrying" @click="retryPending">
          {{ t("documents.ai.retryAll") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert
      v-if="documents.lost || documents.problem === 'offline'"
      tone="warning"
      :title="t('documents.offline')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="documents.load()">
          {{ t("documents.list.refresh") }}
        </BaseButton>
      </template>
    </BaseAlert>

    <UploadZone
      v-if="!readOnly"
      :incoming="incoming"
      @uploaded="onUploaded"
      @read-only="documents.readOnly = true"
    />

    <!-- Una única región educada fuera de la lista. -->
    <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ announcement }}</p>

    <div v-if="batchRunning" class="flex flex-col gap-1" data-testid="batch-progress">
      <p class="text-text">
        {{ t("documents.progress.running", { done: batch.done, total: batch.total }) }}
      </p>
      <div
        role="progressbar"
        :aria-valuemin="0"
        :aria-valuemax="batch.total"
        :aria-valuenow="batch.done"
        :aria-label="t('documents.progress.running', { done: batch.done, total: batch.total })"
        class="h-2 w-full overflow-hidden rounded-full bg-surface-alt"
      >
        <div class="h-full bg-primary" :style="{ width: `${(batch.done / batch.total) * 100}%` }" />
      </div>
    </div>
    <BaseButton v-if="batchFinished && firstToReview" size="lg" @click="open(firstToReview.id)">
      {{ t("documents.list.reviewFirst") }}
    </BaseButton>

    <div role="group" :aria-label="t('documents.filter.label')" class="flex flex-wrap gap-2">
      <button
        v-for="key in Object.keys(FILTERS) as FilterKey[]"
        :key="key"
        type="button"
        :aria-pressed="active === key"
        class="focus-ring min-h-[44px] rounded-full border-2 px-4"
        :class="
          active === key
            ? 'border-primary bg-primary text-on-primary'
            : 'border-border-strong bg-surface-alt text-text'
        "
        @click="select(key)"
      >
        {{ t(`documents.filter.${key}`) }}
      </button>
    </div>

    <h2 ref="resultsHeading" tabindex="-1" class="sr-only">{{ t("documents.list.label") }}</h2>

    <!-- Estados: cargando, error, vacío, lista -->
    <BaseAlert
      v-if="documents.problem === 'server'"
      tone="danger"
      :title="t('documents.error.list')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="documents.load()">
          {{ t("documents.error.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <ul v-if="documents.loading && !documents.loaded" :aria-busy="true" class="flex flex-col gap-2">
      <li
        v-for="n in 3"
        :key="n"
        class="h-14 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
      <li class="sr-only" role="status">{{ t("documents.loading") }}</li>
    </ul>
    <section
      v-else-if="empty && active === 'approved'"
      class="flex flex-col gap-2 py-6 text-center"
    >
      <h2 class="font-display text-xl text-text">{{ t("documents.empty.none.title") }}</h2>
      <p class="text-text">{{ t("documents.empty.none.body") }}</p>
      <p class="text-sm text-muted">{{ t("documents.empty.none.privacy") }}</p>
      <DemoTryButton />
    </section>
    <section v-else-if="empty" class="flex flex-col items-center gap-3 py-6 text-center">
      <p class="text-muted">{{ emptyText }}</p>
      <BaseButton v-if="active !== 'review'" variant="secondary" @click="clearFilter">
        {{ t("documents.filter.clear") }}
      </BaseButton>
    </section>
    <ul v-else-if="rows.length" class="flex flex-col gap-2" :aria-label="t('documents.list.label')">
      <li v-for="d in rows" :key="d.id">
        <DocumentRow
          :document="d"
          :confirmed="d.id in confirmed"
          :must-review="mustReview.has(d.id)"
          :read-only="readOnly"
          :busy="acting === d.id"
          :error="rowErrors[d.id]"
          @act="act(d, $event)"
        />
      </li>
    </ul>

    <BaseButton
      v-if="documents.nextCursor"
      variant="secondary"
      :loading="documents.loadingMore"
      @click="documents.loadMore()"
    >
      {{ t("documents.list.more") }}
    </BaseButton>
  </main>
</template>
