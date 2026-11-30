<script setup lang="ts">
// Pantalla «Documentos» (docs/05 §3): subida, filtros, listado con progreso por SSE.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRouter } from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { PROBLEM } from "@/api/problem";
import { formatDate } from "@/lib/format";
import { useDocumentsStore } from "@/stores/documents";
import type { DocumentStatus } from "./api";
import { statusTone } from "./status";
import UploadZone from "./UploadZone.vue";

const { t } = useI18n();
const router = useRouter();
const documents = useDocumentsStore();

type FilterKey = "review" | "processing" | "approved" | "problems" | "excluded";
const FILTERS: Record<FilterKey, DocumentStatus[]> = {
  review: ["needs_review", "ready"],
  processing: ["uploaded", "read"],
  approved: ["approved"],
  problems: ["failed", "discarded"],
  excluded: ["excluded"],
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
const empty = computed(() => documents.loaded && documents.items.length === 0);

function say(text: string) {
  // Un único anuncio cada 3 s como mínimo (docs/05 §3.2).
  const now = Date.now();
  if (now - lastAnnounce < 3000) return;
  lastAnnounce = now;
  announcement.value = text;
}

async function select(key: FilterKey) {
  active.value = key;
  await documents.setFilter(FILTERS[key]);
  resultsHeading.value?.focus();
}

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

function open(id: string) {
  void router.push({ name: "document-review", params: { id } });
}

function onVisible() {
  if (document.visibilityState === "visible" && documents.loaded) void documents.load();
}

onMounted(async () => {
  void documents.connect();
  document.addEventListener("visibilitychange", onVisible);
  await documents.setFilter(FILTERS.review);
  // Por defecto «Para revisar»; si no hay nada, «Aprobados» (docs/05 §2).
  if (documents.items.length === 0 && !documents.problem) await select("approved");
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
        <BaseButton variant="secondary" :loading="retrying" @click="retryPending">
          {{ t("documents.ai.retryAll") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <BaseAlert v-else-if="aiDown" tone="warning" :title="t('documents.ai.unavailable.title')">
      {{ t("documents.ai.unavailable.body") }}
      <template v-if="retriable.length" #actions>
        <BaseButton variant="secondary" :loading="retrying" @click="retryPending">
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

    <UploadZone v-if="!readOnly" @uploaded="onUploaded" @read-only="documents.readOnly = true" />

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
    <ul v-if="documents.loading && !documents.loaded" :aria-busy="true" class="flex flex-col gap-2">
      <li
        v-for="n in 3"
        :key="n"
        class="h-14 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
      <li class="sr-only" role="status">{{ t("documents.loading") }}</li>
    </ul>
    <BaseAlert
      v-else-if="documents.problem && documents.items.length === 0"
      tone="danger"
      :title="t('documents.error.list')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="documents.load()">
          {{ t("documents.error.retry") }}
        </BaseButton>
      </template>
    </BaseAlert>
    <section
      v-else-if="empty && active === 'approved'"
      class="flex flex-col gap-2 py-6 text-center"
    >
      <h2 class="font-display text-xl text-text">{{ t("documents.empty.none.title") }}</h2>
      <p class="text-text">{{ t("documents.empty.none.body") }}</p>
      <p class="text-sm text-muted">{{ t("documents.empty.none.privacy") }}</p>
    </section>
    <p v-else-if="empty" class="py-6 text-center text-muted">
      {{ active === "review" ? t("documents.empty.review") : t("documents.empty.filter") }}
    </p>
    <ul v-else class="flex flex-col gap-2" :aria-label="t('documents.list.label')">
      <li v-for="d in documents.items" :key="d.id">
        <RouterLink
          :to="{ name: 'document-review', params: { id: d.id } }"
          :aria-label="t('documents.list.open', { name: d.filename })"
          class="focus-ring flex min-h-14 items-center justify-between gap-3 rounded-md border border-border bg-surface p-3"
        >
          <span class="flex min-w-0 flex-col">
            <span class="break-words text-text">{{ d.filename }}</span>
            <span class="text-sm text-muted">
              <template v-if="d.kind">{{ t(`documents.kind.${d.kind}`) }} · </template
              >{{ t("documents.list.uploadedAt", { date: formatDate(d.uploaded_at) }) }}
              <template v-if="d.review_reason_count">
                ·
                {{
                  t(
                    "documents.upload.reviewCount",
                    { count: d.review_reason_count },
                    d.review_reason_count,
                  )
                }}
              </template>
            </span>
          </span>
          <BaseBadge :tone="statusTone(d.status)" class="shrink-0">
            {{ t(`documents.status.${d.status}`) }}
          </BaseBadge>
        </RouterLink>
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
