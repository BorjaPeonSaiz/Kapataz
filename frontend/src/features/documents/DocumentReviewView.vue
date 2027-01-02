<script setup lang="ts">
// Revisión de un documento importado (docs/05 §4 a §7, RF-IN-04 a RF-IN-08). Escritorio: PDF y
// datos en dos paneles; móvil: pestañas «Datos» y «Documento». El contenedor de los dos paneles
// está en una sola plantilla (clases `sm:`/`lg:` y `tab`), fácil de pasar a apilado si Borja lo pide.
import { computed, nextTick, onMounted, onBeforeUnmount, provide, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  RouterLink,
  useRoute,
  useRouter,
} from "vue-router";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { PROBLEM } from "@/api/problem";
import { failedState } from "@/api/result";
import { formatDate, formatMoney } from "@/lib/format";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useDocumentsStore } from "@/stores/documents";
import {
  correctExtraction,
  getCustomerCandidates,
  getDocument,
  getDocumentFile,
  getSupplierCandidates,
  type ApiFailure,
  type ApiResult,
  type CustomerCandidates,
  type DocumentDetail,
  type DocumentKind,
  type DocumentStatus,
  type PendingReason,
  type ReviewReason,
  type ReviewReasonCode,
  type SupplierCandidates,
} from "./api";
import { REVIEW_CONTEXT, type FieldInfo } from "./context";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LoadState from "@/components/base/LoadState.vue";
import { leaveQuestion } from "@/components/editor/leaveQuestion";
import ExtractionFields from "./ExtractionFields.vue";
import { fromValues, locToPath, toValues, type ExtractionForm } from "./form";
import { isSupplierKind, type KindChoice } from "./kinds";
import KindSelect from "./KindSelect.vue";
import type { PdfMark } from "./marks";
import PartyBlock from "./PartyBlock.vue";
import PdfViewer from "./PdfViewer.vue";
import PhotoInput from "./PhotoInput.vue";
import ReasonCard from "./ReasonCard.vue";
import {
  ackableCounts,
  fieldLabels,
  isAckable,
  reasonKey,
  reasonText,
  remainingCount,
  resolvePending,
  sortReasons,
} from "./reasons";
import { failedByPhoto, needsNewPhoto, statusTone } from "./status";

const { t, te } = useI18n();
const route = useRoute();
const router = useRouter();
const documents = useDocumentsStore();
const aiNotice = useAiNoticeStore();
const id = computed(() => String(route.params.id));

type View = "loading" | "ready" | "error" | "offline" | "notFound";
const view = ref<View>("loading");
const detail = ref<DocumentDetail | null>(null);
const file = ref<Blob | null>(null);
const fileState = ref<"loading" | "ready" | "error" | "offline">("loading");
/** Fotos que no se llegaron a convertir: no hay PDF que enseñar. */
const withoutPdf = ref(false);
// Los clientes o, si es una compra, los proveedores con los que se puede enlazar.
const candidates = ref<CustomerCandidates | SupplierCandidates | null>(null);
const partyChoice = ref("");
const partyRefreshed = ref(false);

const form = ref<ExtractionForm | null>(null);
let baseline = "";
// La clase elegida. Con un emisor dudoso no hay ninguna de partida: la elige la persona (RN-14).
const kindChoice = ref<KindChoice>("");
const savedKind = ref<KindChoice>("");
const rescueKind = ref<KindChoice>("");
const fieldErrors = ref<Record<string, string>>({});
// Códigos de aviso aceptados («Lo dejo así»): el servidor acepta por código.
const acknowledged = ref(new Set<ReviewReasonCode>());
const blocked = ref<PendingReason[] | null>(null);
const pendingKeys = ref(new Set<string>());

const tab = ref<"data" | "document">("data");
const page = ref(1);
const activePath = ref<string | null>(null);

type Busy = "save" | "approve" | "exclude" | "delete" | "reopen" | "retry" | "reclassify" | null;
const busy = ref<Busy>(null);
type Message = {
  tone: "success" | "info" | "danger";
  text: string;
  undo?: boolean;
  /** Mensaje de «Aprobado»: habilita «Siguiente» y «Volver a la lista». */
  approved?: boolean;
} | null;
const message = ref<Message>(null);
const messageEl = ref<HTMLElement | null>(null);
const blockedEl = ref<HTMLElement | null>(null);
const titleEl = ref<HTMLElement | null>(null);

const showExclude = ref(false);
const showDelete = ref(false);
const showLeave = ref(false);
const question = leaveQuestion(() => {
  showLeave.value = true;
});

const status = computed<DocumentStatus | null>(() => detail.value?.status ?? null);
const editable = computed(() => status.value === "needs_review" || status.value === "ready");
// RN-12: sin suscripción activa se puede mirar, pero no cambiar nada.
const locked = computed(() => documents.readOnly);
// S4-11: uno que nunca ha contado para nada se puede borrar; los demás se excluyen (RN-08).
const deletable = computed(() => status.value === "discarded" || status.value === "failed");
const readonlyForm = computed(() => !editable.value || locked.value);
const extraction = computed(() => detail.value?.extraction ?? null);
const kindDirty = computed(() => kindChoice.value !== savedKind.value);
const dirty = computed(
  () => form.value !== null && (kindDirty.value || JSON.stringify(form.value) !== baseline),
);
/** La clase con la que se pintan los campos: la elegida o, si no, la que se leyó. */
const shownKind = computed<DocumentKind>(() => {
  const chosen = kindChoice.value;
  return chosen && chosen !== "otro" ? chosen : extraction.value!.kind;
});
const purchase = computed(() => isSupplierKind(detail.value?.kind));
/** Los candidatos son del lado guardado: al cambiar de lado no valen hasta guardar. */
const partyReady = computed(
  () => kindChoice.value !== "" && isSupplierKind(shownKind.value) === purchase.value,
);
const fromPurchases = computed(() => route.query.desde === "compras");
/** A Compras se vuelve con los filtros que había, si se vino de allí. */
const backTo = computed(() => {
  if (!fromPurchases.value) return { name: "documents" };
  const back = router.options.history.state.back;
  return typeof back === "string" && /^\/compras(\?|$)/.test(back) ? back : { name: "purchases" };
});

const labels = computed(() => fieldLabels(extraction.value?.fields ?? []));
const reasons = computed(() => sortReasons(detail.value?.review_reasons ?? []));
/** Los datos que coinciden con el otro documento, si se leyeron los tres. */
const duplicateText = computed(() => {
  const values = extraction.value?.values;
  const issuer = values?.issuer?.name;
  if (!issuer || !values?.number || !values.issue_date) return "";
  return t("documents.reason.posible_duplicadoDetail", {
    issuer,
    number: values.number,
    date: formatDate(values.issue_date),
  });
});
const suspiciousPage = computed(
  () => detail.value?.suspicious_content.find((s) => s.page !== null)?.page ?? null,
);

// Campos dudosos: los que cita un motivo y los de confianza baja. El número une la marca del
// PDF, la tarjeta de aviso y la insignia del campo.
const infos = computed<Record<string, FieldInfo>>(() => {
  const out: Record<string, FieldInfo> = {};
  const located = new Map(extraction.value?.fields.map((f) => [f.path, f]) ?? []);
  let n = 0;
  const mark = (path: string) => {
    if (out[path]?.doubtful) return;
    out[path] = { doubtful: true, n: ++n, location: located.get(path)?.location ?? null };
  };
  for (const r of reasons.value) if (r.field) mark(r.field);
  for (const f of extraction.value?.fields ?? []) if (f.confidence === "low") mark(f.path);
  return out;
});
const marks = computed<PdfMark[]>(() =>
  Object.entries(infos.value).flatMap(([path, info]) =>
    info.location && info.n
      ? [{ key: path, n: info.n, location: info.location, active: path === activePath.value }]
      : [],
  ),
);
provide(REVIEW_CONTEXT, {
  infos,
  errors: fieldErrors,
  readonly: readonlyForm,
  showInPdf,
  focused,
});

const ackCounts = computed(() => ackableCounts(reasons.value));
// Primera tarjeta de cada código aceptable: es la que lleva la casilla.
const keepOwner = computed(() => {
  const seen = new Set<string>();
  return reasons.value.map((r) => {
    if (!isAckable(r) || seen.has(r.code)) return false;
    seen.add(r.code);
    return true;
  });
});
const remaining = computed(() => remainingCount(reasons.value, acknowledged.value));
const badgeTone = computed(() => statusTone(status.value));

const nextToReview = computed(
  () =>
    documents.items.find(
      (d) => d.id !== id.value && (d.status === "needs_review" || d.status === "ready"),
    ) ?? null,
);

function applyDetail(d: DocumentDetail) {
  detail.value = d;
  form.value = d.extraction ? fromValues(d.extraction.values) : null;
  baseline = JSON.stringify(form.value);
  savedKind.value = d.issuer_doubt ? "" : (d.extraction?.kind ?? "");
  kindChoice.value = savedKind.value;
  fieldErrors.value = {};
  // Una casilla marcada se pierde si ya no queda ningún aviso de ese código.
  const codes = new Set(d.review_reasons.filter(isAckable).map((r) => r.code));
  acknowledged.value = new Set([...acknowledged.value].filter((c) => codes.has(c)));
}

// Cada lectura nueva deja sin efecto a las anteriores: una respuesta vieja puede ser de otro
// documento o, al cambiar de clase, del otro lado (clientes por proveedores).
let loadSeq = 0;
let candidatesSeq = 0;
async function loadCandidates() {
  const mine = ++candidatesSeq;
  if (!editable.value) {
    candidates.value = null;
    return;
  }
  try {
    const r = await (purchase.value ? getSupplierCandidates : getCustomerCandidates)(id.value);
    if (!r.ok || mine !== candidatesSeq) return;
    const had = partyChoice.value;
    candidates.value = r.data;
    if (had && !r.data.similar.some((c) => c.id === had)) {
      partyChoice.value = "";
      partyRefreshed.value = true;
    }
  } catch {
    // Sin candidatos se aprueba igual: el servidor une por NIF o crea el cliente o el proveedor.
  }
}

function applyFile(f: ApiResult<Blob>) {
  file.value = f.ok ? f.data : null;
  withoutPdf.value = !f.ok && f.type === PROBLEM.documentWithoutPdf;
  fileState.value = f.ok ? "ready" : failedState(f);
}

/** Solo el PDF: volver a leer los datos borraría lo que se esté corrigiendo. */
async function loadFile() {
  const mine = loadSeq;
  fileState.value = "loading";
  try {
    const f = await getDocumentFile(id.value);
    if (mine === loadSeq) applyFile(f);
  } catch {
    if (mine === loadSeq) fileState.value = "offline";
  }
}

async function load(keepMessage = false) {
  if (!keepMessage) message.value = null;
  if (!detail.value) view.value = "loading";
  const mine = ++loadSeq;
  try {
    const [d, f] = await Promise.all([getDocument(id.value), getDocumentFile(id.value)]);
    if (mine !== loadSeq) return;
    if (!d.ok) {
      view.value = d.status === 404 ? "notFound" : "error";
      return;
    }
    applyDetail(d.data);
    applyFile(f);
    view.value = "ready";
    await loadCandidates();
  } catch {
    if (mine === loadSeq) view.value = "offline";
  }
}

function networkError() {
  message.value = { tone: "danger", text: t("documents.error.network") };
}

function announce(next: Message) {
  message.value = next;
  void nextTick(() => messageEl.value?.focus());
}

function handleFailure(f: ApiFailure): boolean {
  if (f.type === PROBLEM.subscriptionInactive) {
    documents.readOnly = true;
    message.value = null;
    return true;
  }
  if (f.status === 409) {
    announce({ tone: "info", text: t("documents.review.stale") });
    void load(true);
    return true;
  }
  if (f.status === 404) {
    view.value = "notFound";
    return true;
  }
  return false;
}

async function save(): Promise<boolean> {
  if (!form.value || busy.value) return false;
  // «Otro»: no se importa. El resto de los cambios ya no importan.
  if (kindChoice.value === "otro") {
    await doExclude();
    return status.value === "excluded";
  }
  busy.value = "save";
  const target = id.value;
  message.value = null;
  fieldErrors.value = {};
  try {
    const chosen = kindDirty.value && kindChoice.value ? { kind: kindChoice.value } : {};
    const r = await correctExtraction(target, { ...toValues(form.value), ...chosen });
    if (target !== id.value) return r.ok;
    if (r.ok) {
      // Con quién se enlaza: su clase, su nombre y su NIF.
      const who = (d: DocumentDetail | null) => {
        const values = d?.extraction?.values;
        const party = isSupplierKind(d?.kind) ? values?.issuer : values?.customer;
        return JSON.stringify([isSupplierKind(d?.kind), party?.name, party?.tax_id]);
      };
      const before = who(detail.value);
      const wasPurchase = purchase.value;
      applyDetail(r.data);
      blocked.value = null;
      pendingKeys.value = new Set();
      announce({ tone: "success", text: t("documents.action.saved") });
      documents.applyDetail(r.data);
      if (before !== who(r.data)) {
        candidates.value = null;
        // Un cliente elegido no vale como proveedor, ni al revés.
        if (wasPurchase !== purchase.value) partyChoice.value = "";
        void loadCandidates();
      }
      return true;
    }
    if (r.status === 422 && r.errors?.length) {
      const next: Record<string, string> = {};
      for (const e of r.errors) next[locToPath(e.loc)] ||= e.msg;
      fieldErrors.value = next;
      message.value = { tone: "danger", text: t("documents.error.save") };
      void nextTick(() => messageEl.value?.focus());
    } else if (!handleFailure(r)) {
      message.value = { tone: "danger", text: t("documents.error.save") };
    }
  } catch {
    if (target === id.value) networkError();
  } finally {
    busy.value = null;
  }
  return false;
}

async function approve() {
  if (busy.value) return;
  // Con cambios sin guardar, primero se guarda: se ven los avisos recalculados antes de aprobar.
  if (dirty.value) {
    await save();
    return;
  }
  busy.value = "approve";
  const target = id.value;
  message.value = null;
  try {
    const r = await documents.approve(target, {
      acknowledged: [...ackCounts.value.keys()].filter((c) => acknowledged.value.has(c)),
      ...(purchase.value
        ? { supplier_id: partyChoice.value || null }
        : { customer_id: partyChoice.value || null }),
    });
    if (target !== id.value) return;
    if (r.ok) {
      applyDetail(r.data);
      blocked.value = null;
      pendingKeys.value = new Set();
      candidates.value = null;
      const text = purchase.value ? "documents.purchase.approved" : "documents.action.approved";
      announce({ tone: "success", text: t(text), approved: true });
    } else if (r.type === PROBLEM.approvalBlocked && r.pendingReasons) {
      blocked.value = r.pendingReasons;
      pendingKeys.value = new Set(r.pendingReasons.map(reasonKey));
      // El 409 no trae importes: si falta algún motivo en el detalle, se vuelve a pedir.
      if (r.pendingReasons.some((p) => !resolvePending(p, reasons.value).found)) await load(true);
      await nextTick();
      blockedEl.value?.focus();
    } else if (r.type === PROBLEM.supplierNotFound) {
      // El elegido se ha fusionado o borrado entretanto: se piden otra vez, ya sin él.
      partyChoice.value = "";
      announce({ tone: "info", text: t("documents.review.supplierGone") });
      await loadCandidates();
    } else if (!handleFailure(r)) {
      networkError();
    }
  } catch {
    if (target === id.value) networkError();
  } finally {
    busy.value = null;
  }
}

async function run(
  kind: Exclude<Busy, null | "save" | "approve" | "delete">,
  action: () => Promise<ApiResult<DocumentDetail>>,
  ok: Message,
) {
  if (busy.value) return;
  busy.value = kind;
  const target = id.value;
  message.value = null;
  try {
    const r = await action();
    if (target !== id.value) return;
    if (r.ok) {
      applyDetail(r.data);
      blocked.value = null;
      if (ok) announce(ok);
      if (editable.value) await loadCandidates();
    } else if (!handleFailure(r)) networkError();
  } catch {
    if (target === id.value) networkError();
  } finally {
    busy.value = null;
  }
}

function exclude() {
  if (status.value === "approved") showExclude.value = true;
  else void doExclude();
}
function doExclude() {
  showExclude.value = false;
  return run("exclude", () => documents.exclude(id.value), {
    tone: "info",
    text: t("documents.action.excluded"),
    undo: true,
  });
}
async function doDelete() {
  showDelete.value = false;
  if (busy.value) return;
  busy.value = "delete";
  const target = id.value;
  message.value = null;
  try {
    const r = await documents.remove(target);
    if (target !== id.value) return;
    // `replace`: «Atrás» no vuelve a un documento que ya no existe.
    if (r.ok) await router.replace(backTo.value);
    else if (!handleFailure(r)) networkError();
  } catch {
    if (target === id.value) networkError();
  } finally {
    busy.value = null;
  }
}
const reopen = () => run("reopen", () => documents.reopen(id.value), null);
// Las dos vuelven a leer el documento con Claude.
async function retry() {
  if (!(await aiNotice.ensure())) return;
  await run("retry", () => documents.retry(id.value), null);
}
async function reclassify() {
  if (!(await aiNotice.ensure())) return;
  const kind = rescueKind.value;
  if (kind && kind !== "otro") {
    await run("reclassify", () => documents.reclassify(id.value, kind), null);
  }
}

// «Hacer otra foto»: la cámara se abre aquí y las fotos siguen en la hoja de Documentos.
const photoInput = ref<InstanceType<typeof PhotoInput> | null>(null);
function onNewPhotos(files: File[]) {
  documents.handOverPhotos(files);
  void router.push({ name: "documents" });
}

function focusField(path: string) {
  tab.value = "data";
  activePath.value = path;
  void nextTick(() => {
    const el = document.querySelector<HTMLElement>(
      `[data-field="${CSS.escape(path)}"] :is(input, select)`,
    );
    el?.focus();
    el?.scrollIntoView?.({ block: "center" });
  });
}
function goToReason(r: Pick<ReviewReason, "code" | "field">) {
  if (r.code === "emisor_dudoso") focusField("kind");
  else if (r.code === "contenido_sospechoso" && suspiciousPage.value) {
    page.value = suspiciousPage.value;
    tab.value = "document";
  } else if (r.field) focusField(r.field);
  else {
    // Sin un dato al que ir («Posible duplicado»): se resuelve en su propia tarjeta.
    tab.value = "data";
    void nextTick(() =>
      document
        .querySelector<HTMLElement>(`[data-reason="${CSS.escape(r.code)}"] :is(input, button, a)`)
        ?.focus(),
    );
  }
}
function showInPdf(path: string) {
  const loc = infos.value[path]?.location;
  if (!loc) return;
  activePath.value = path;
  page.value = loc.page;
  tab.value = "document";
}
function focused(path: string) {
  activePath.value = path;
  const loc = infos.value[path]?.location;
  if (loc) page.value = loc.page;
}
function firstPending() {
  const r = blocked.value?.[0];
  if (r) goToReason(r);
}

function onTabKey(e: KeyboardEvent) {
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    tab.value = tab.value === "data" ? "document" : "data";
    e.preventDefault();
    void nextTick(() => document.getElementById(`tab-${tab.value}`)?.focus());
  }
}

function openNext() {
  const n = nextToReview.value;
  if (n) void router.push({ name: "document-review", params: { id: n.id } });
}

// Aviso al salir con cambios sin guardar.
function canLeave() {
  if (!dirty.value) return true;
  return question.ask();
}
onBeforeRouteLeave(canLeave);
// «Ver el otro» y «atrás» entre dos documentos no salen de la pantalla, pero pierden lo mismo.
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || canLeave());
function decideLeave(go: boolean) {
  showLeave.value = false;
  question.answer(go);
}
async function saveAndLeave() {
  const ok = await save();
  decideLeave(ok);
}

// El progreso llega por SSE: si el documento cambia de estado desde fuera, se relee el detalle.
watch(
  () => documents.items.find((d) => d.id === id.value)?.status,
  (s) => {
    if (s && detail.value && s !== detail.value.status && !busy.value) void load(true);
  },
);
watch(id, () => {
  detail.value = null;
  form.value = null;
  file.value = null;
  page.value = 1;
  activePath.value = null;
  candidates.value = null;
  candidatesSeq++;
  partyChoice.value = "";
  partyRefreshed.value = false;
  rescueKind.value = "";
  acknowledged.value = new Set();
  blocked.value = null;
  void open();
});

async function open() {
  const opened = id.value;
  await load();
  await nextTick();
  if (opened !== id.value) return;
  // Una foto que hay que repetir lleva el foco a su botón (docs/10 §10).
  const retake = document.querySelector<HTMLElement>('[data-testid="retake-photo"]');
  (retake ?? titleEl.value)?.focus();
}
onMounted(() => {
  void documents.connect();
  void open();
});
onBeforeUnmount(() => documents.disconnect());
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-7xl flex-col gap-4 p-4 pb-0">
    <RouterLink
      :to="backTo"
      class="focus-ring inline-flex min-h-[44px] items-center text-primary underline"
    >
      ‹ {{ fromPurchases ? t("purchases.title") : t("documents.review.back") }}
    </RouterLink>

    <BaseAlert v-if="view === 'notFound'" tone="danger" :title="t('documents.review.notFound')" />
    <LoadState
      v-else-if="view !== 'ready'"
      :state="view"
      :loading="t('documents.review.loading')"
      :error="t('documents.review.error')"
      @retry="load()"
    >
      <!-- Con la forma de la revisión: el documento a un lado y sus datos al otro. -->
      <div class="grid gap-6 lg:grid-cols-12">
        <div
          class="hidden aspect-[210/297] animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none sm:block lg:col-span-5"
        />
        <div class="flex flex-col gap-3 lg:col-span-7">
          <div
            v-for="n in 5"
            :key="n"
            class="h-14 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
          />
        </div>
      </div>
    </LoadState>

    <template v-else-if="detail">
      <header class="flex flex-col gap-2">
        <h1
          ref="titleEl"
          tabindex="-1"
          class="line-clamp-2 break-words font-display text-2xl text-text outline-none"
        >
          {{ detail.filename }}
        </h1>
        <div class="flex flex-wrap items-center gap-2 text-sm text-muted">
          <BaseBadge v-if="needsNewPhoto(detail)" tone="warning">
            {{ t("documents.status.retakePhoto") }}
          </BaseBadge>
          <BaseBadge v-else :tone="badgeTone">
            {{ t(`documents.status.${detail.status}`) }}
          </BaseBadge>
          <BaseBadge v-if="detail.status === 'approved' && purchase" tone="progress" icon="cart">
            {{ t("documents.purchase.badge") }}
          </BaseBadge>
          <BaseBadge v-else-if="detail.status === 'approved'" tone="neutral">
            {{ t("documents.history.badge") }}
          </BaseBadge>
          <!-- Con el emisor dudoso, la clase leída no se da por cierta. -->
          <span v-if="detail.kind && !detail.issuer_doubt">{{
            t(`documents.kind.${detail.kind}`)
          }}</span>
          <span>{{
            t("documents.list.uploadedAt", { date: formatDate(detail.uploaded_at) })
          }}</span>
        </div>
      </header>

      <div
        ref="messageEl"
        tabindex="-1"
        class="outline-none"
        role="status"
        aria-live="polite"
        data-testid="review-message"
      >
        <BaseAlert v-if="message" :tone="message.tone" :title="message.text" quiet>
          <template v-if="message.undo && !locked" #actions>
            <BaseButton write variant="secondary" :loading="busy === 'reopen'" @click="reopen">
              {{ t("documents.action.undo") }}
            </BaseButton>
          </template>
        </BaseAlert>
      </div>

      <!-- Móvil: pestañas. Desde sm los dos paneles se ven a la vez. -->
      <div
        role="tablist"
        :aria-label="t('documents.review.tabs')"
        class="flex gap-2 sm:hidden"
        @keydown="onTabKey"
      >
        <button
          id="tab-data"
          type="button"
          role="tab"
          :aria-selected="tab === 'data'"
          :tabindex="tab === 'data' ? 0 : -1"
          class="focus-ring min-h-[44px] flex-1 rounded-md border-2 px-3"
          :class="
            tab === 'data' ? 'border-primary bg-surface-alt text-text' : 'border-border text-muted'
          "
          @click="tab = 'data'"
        >
          {{ t("documents.review.tabData") }}
        </button>
        <button
          id="tab-document"
          type="button"
          role="tab"
          :aria-selected="tab === 'document'"
          :tabindex="tab === 'document' ? 0 : -1"
          class="focus-ring min-h-[44px] flex-1 rounded-md border-2 px-3"
          :class="
            tab === 'document'
              ? 'border-primary bg-surface-alt text-text'
              : 'border-border text-muted'
          "
          @click="tab = 'document'"
        >
          {{ t("documents.review.tabDocument") }}
        </button>
      </div>

      <div class="flex flex-col gap-6 lg:grid lg:grid-cols-12">
        <section
          class="lg:sticky lg:top-below-notices lg:col-span-5 lg:self-start"
          :class="tab === 'document' ? 'block' : 'hidden sm:block'"
          role="tabpanel"
          aria-labelledby="tab-document"
        >
          <h2 class="mb-2 hidden font-display text-lg text-text sm:block">
            {{ t("documents.review.documentHeading") }}
          </h2>
          <BaseButton class="mb-2 sm:hidden" variant="ghost" @click="tab = 'data'">
            {{ t("documents.review.backToData") }}
          </BaseButton>
          <PdfViewer v-if="file" v-model:page="page" :file="file" :marks="marks" />
          <p v-else-if="withoutPdf" class="text-muted">
            {{ t("errors.problem.documentWithoutPdf") }}
          </p>
          <LoadState
            v-else-if="fileState !== 'ready'"
            :state="fileState"
            :loading="t('documents.pdf.loading')"
            :error="t('documents.pdf.loadError')"
            @retry="loadFile"
          />
        </section>

        <section
          class="flex min-w-0 flex-col gap-4 lg:col-span-7"
          :class="tab === 'data' ? 'flex' : 'hidden sm:flex'"
          role="tabpanel"
          aria-labelledby="tab-data"
        >
          <h2 class="hidden font-display text-lg text-text sm:block">
            {{ t("documents.review.dataHeading") }}
          </h2>

          <BaseAlert v-if="locked" tone="info" :title="t('documents.readOnly')" quiet />

          <BaseAlert
            v-if="detail.status === 'uploaded' || detail.status === 'read'"
            tone="info"
            :title="t('documents.review.processing')"
            quiet
          />

          <BaseAlert
            v-if="detail.status === 'discarded'"
            tone="info"
            :title="t(`documents.discard.${detail.discarded_as ?? 'desconocido'}`)"
            quiet
          >
            <KindSelect
              v-if="!locked"
              v-model="rescueKind"
              :label="t('documents.reclassify.ask')"
              :hint="t('documents.reclassify.hint')"
            />
            <template v-if="!locked" #actions>
              <BaseButton
                write
                variant="secondary"
                :loading="busy === 'reclassify'"
                :disabled="!rescueKind"
                @click="reclassify"
              >
                {{ t("documents.reclassify.action") }}
              </BaseButton>
            </template>
          </BaseAlert>

          <BaseAlert
            v-if="detail.status === 'failed'"
            :tone="failedByPhoto(detail) ? 'warning' : 'danger'"
            quiet
            :title="
              te(`documents.failure.${detail.failure}`)
                ? t(`documents.failure.${detail.failure}`)
                : (detail.failure_message ?? t('documents.failure.internal'))
            "
          >
            <template v-if="failedByPhoto(detail) && !locked" #actions>
              <BaseButton data-testid="retake-photo" @click="photoInput?.open()">
                {{ t("documents.photos.retake") }}
              </BaseButton>
              <PhotoInput ref="photoInput" @photos="onNewPhotos" />
            </template>
            <template v-else-if="detail.failure_retriable && !locked" #actions>
              <BaseButton write variant="secondary" :loading="busy === 'retry'" @click="retry">
                {{
                  busy === "retry" ? t("documents.action.retrying") : t("documents.action.retry")
                }}
              </BaseButton>
            </template>
          </BaseAlert>

          <p v-if="detail.status === 'approved'" class="text-sm text-muted">
            {{ purchase ? t("documents.purchase.note") : t("documents.history.note") }}
            {{ t("documents.approvedOn", { date: formatDate(detail.approved_at) }) }}
          </p>
          <p v-if="detail.status === 'approved' && detail.customer" class="text-text">
            {{ t("documents.customer.linked", { name: detail.customer.name }) }}
          </p>
          <p v-if="detail.status === 'approved' && detail.supplier" class="text-text">
            {{ t("documents.supplier.linked", { name: detail.supplier.name }) }}
          </p>
          <BaseAlert
            v-if="detail.status === 'excluded'"
            tone="info"
            quiet
            :title="t('documents.excluded.note')"
          />

          <!-- Alerta del 409 aprobacion-bloqueada -->
          <div ref="blockedEl" tabindex="-1" class="outline-none" data-testid="approve-blocked">
            <BaseAlert v-if="blocked" tone="danger" :title="t('documents.approve.blocked.title')">
              <p>{{ t("documents.approve.blocked.body") }}</p>
              <ul class="list-disc pl-5">
                <li v-for="(r, i) in blocked" :key="i">
                  {{ reasonText(t, te, resolvePending(r, reasons).reason, labels) }}
                </li>
              </ul>
              <template #actions>
                <BaseButton variant="secondary" @click="firstPending">
                  {{ t("documents.approve.blocked.first") }}
                </BaseButton>
              </template>
            </BaseAlert>
          </div>

          <section
            v-if="reasons.length && detail.status !== 'approved'"
            class="flex flex-col gap-3"
          >
            <h3 class="font-display text-lg text-text">{{ t("documents.review.reasonsTitle") }}</h3>
            <ReasonCard
              v-for="(r, i) in reasons"
              :key="i"
              :reason="r"
              :labels="labels"
              :n="r.field ? (infos[r.field]?.n ?? null) : null"
              :page="suspiciousPage"
              :acknowledged="acknowledged.has(r.code)"
              :keep-count="ackCounts.get(r.code) ?? 0"
              :show-keep="keepOwner[i]"
              :readonly="readonlyForm"
              :pending="pendingKeys.has(reasonKey(r))"
              @update:acknowledged="
                (v: boolean) => (v ? acknowledged.add(r.code) : acknowledged.delete(r.code))
              "
              @go-to="goToReason(r)"
            >
              <RouterLink
                v-if="
                  r.code === 'emisor_dudoso' && detail.issuer_doubt === 'no_professional_tax_id'
                "
                :to="{ name: 'profile' }"
                class="focus-ring text-primary underline"
              >
                {{ t("documents.reason.emisor_dudosoAddTaxId") }}
              </RouterLink>
              <template v-else-if="r.code === 'posible_duplicado' && duplicateText">
                {{ duplicateText }}
              </template>
              <template #link>
                <LinkButton
                  v-if="detail.duplicate_of"
                  variant="secondary"
                  :to="{ name: 'document-review', params: { id: detail.duplicate_of } }"
                >
                  {{ t("documents.review.seeDuplicate") }}
                </LinkButton>
              </template>
            </ReasonCard>
          </section>

          <template v-if="form && extraction">
            <p v-if="isSupplierKind(kindChoice || null) && editable" class="text-sm text-muted">
              {{ t("documents.purchase.note") }}
            </p>
            <KindSelect
              v-model="kindChoice"
              with-other
              :label="t('documents.kindSelect.label')"
              :hint="kindChoice === 'otro' ? t('documents.kindSelect.otherHint') : undefined"
              :readonly="readonlyForm"
            />
            <ExtractionFields
              v-model="form"
              :kind="shownKind"
              :uncertain="!kindChoice"
              :readonly="readonlyForm"
            >
              <template #party>
                <PartyBlock
                  v-if="partyReady"
                  v-model="partyChoice"
                  :party="purchase ? 'supplier' : 'customer'"
                  :candidates="candidates"
                  :refreshed="partyRefreshed"
                  :readonly="readonlyForm"
                />
              </template>
            </ExtractionFields>

            <dl class="grid grid-cols-2 gap-2 rounded-md bg-surface-alt p-3 tabular-nums">
              <dt class="text-muted">{{ t("documents.field.total") }}</dt>
              <dd class="text-right text-2xl text-text">
                {{ formatMoney(extraction.values.total) }}
              </dd>
              <dt v-if="extraction.values.amount_due" class="text-muted">
                {{
                  isSupplierKind(shownKind)
                    ? t("documents.field.amountToPay")
                    : t("documents.field.amountDue")
                }}
              </dt>
              <dd v-if="extraction.values.amount_due" class="text-right text-text">
                {{ formatMoney(extraction.values.amount_due) }}
              </dd>
            </dl>
          </template>
          <p v-else-if="editable || detail.status === 'approved'" class="text-muted">
            {{ t("documents.review.noExtraction") }}
          </p>

          <!-- Barra de acciones -->
          <div
            v-if="
              editable || ['approved', 'excluded', 'failed', 'discarded'].includes(detail.status)
            "
            class="sticky bottom-0 -mx-4 flex flex-col gap-2 border-t border-border bg-surface p-4 pb-[max(1rem,env(safe-area-inset-bottom))]"
          >
            <p v-if="editable" class="text-sm text-text">
              {{
                remaining
                  ? t("documents.review.pending", { count: remaining }, remaining)
                  : t("documents.review.allClear")
              }}
            </p>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <BaseButton
                v-if="detail.status !== 'excluded' && !locked"
                write
                variant="secondary"
                :loading="busy === 'exclude'"
                @click="exclude"
              >
                {{ t("documents.action.exclude") }}
              </BaseButton>
              <BaseButton
                v-if="deletable && !locked"
                variant="danger"
                :loading="busy === 'delete'"
                @click="showDelete = true"
              >
                {{ t("documents.action.delete") }}
              </BaseButton>
              <BaseButton
                v-if="detail.status === 'excluded' && !locked"
                write
                :loading="busy === 'reopen'"
                @click="reopen"
              >
                {{ t("documents.action.reopen") }}
              </BaseButton>
              <div v-if="editable && !locked" class="flex flex-wrap gap-2">
                <BaseButton
                  write
                  :variant="dirty ? 'primary' : 'secondary'"
                  :size="dirty ? 'lg' : 'md'"
                  :loading="busy === 'save'"
                  :disabled="!dirty"
                  @click="save"
                >
                  {{ t("documents.action.save") }}
                </BaseButton>
                <BaseButton
                  write
                  :variant="dirty ? 'secondary' : 'primary'"
                  :size="dirty ? 'md' : 'lg'"
                  :loading="busy === 'approve'"
                  @click="approve"
                >
                  {{ t("documents.action.approve") }}
                </BaseButton>
              </div>
            </div>
            <div
              v-if="detail.status === 'approved' && message?.approved"
              class="flex flex-wrap gap-2"
            >
              <BaseButton v-if="nextToReview" @click="openNext">
                {{ t("documents.action.next") }}
              </BaseButton>
              <RouterLink
                :to="{ name: 'documents' }"
                class="focus-ring inline-flex min-h-[44px] items-center text-primary underline"
              >
                {{ t("documents.action.backToList") }}
              </RouterLink>
            </div>
          </div>
        </section>
      </div>
    </template>

    <ConfirmSheet
      v-if="showExclude"
      write
      danger
      :title="t(purchase ? 'documents.purchase.exclude' : 'documents.exclude.title')"
      :body="t(purchase ? 'documents.purchase.excludeBody' : 'documents.exclude.body')"
      :confirm-label="t(purchase ? 'documents.purchase.exclude' : 'documents.exclude.confirm')"
      :cancel-label="t('documents.exclude.cancel')"
      @confirm="doExclude"
      @cancel="showExclude = false"
    />
    <ConfirmSheet
      v-if="showDelete"
      write
      danger
      :title="t('documents.delete.title')"
      :body="t('documents.delete.body')"
      :confirm-label="t('documents.delete.confirm')"
      :cancel-label="t('documents.delete.cancel')"
      @confirm="doDelete"
      @cancel="showDelete = false"
    />
    <ConfirmSheet
      v-if="showLeave"
      extra-write
      danger
      :title="t('documents.review.unsaved.title')"
      :confirm-label="t('documents.review.unsaved.leave')"
      :cancel-label="t('documents.review.unsaved.stay')"
      :extra-label="t('documents.review.unsaved.save')"
      @confirm="decideLeave(true)"
      @cancel="decideLeave(false)"
      @extra="saveAndLeave"
    />
  </main>
</template>
