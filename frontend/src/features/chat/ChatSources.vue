<script setup lang="ts">
import { computed, ref, useId } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { formatDate } from "@/lib/format";
import type { ChatEntity } from "./sse";

// Fuentes de la respuesta (RF-CO-03, RF-CM-03). El documento del histórico, la compra, la
// factura y el presupuesto enlazan a su pantalla (CA-CH-24, CA-FA-54). El cliente y el proveedor
// no tienen pantalla propia: son texto, para que no parezcan enlaces rotos.
const props = defineProps<{ sources: ChatEntity[]; truncated?: boolean }>();

const VISIBLE = 5;
const { t } = useI18n();
const expanded = ref(false);
const listId = `sources-${useId()}`;

const shown = computed(() => (expanded.value ? props.sources : props.sources.slice(0, VISIBLE)));
const hasMore = computed(() => props.sources.length > VISIBLE);

interface Row {
  id: string;
  title: string;
  detail: string;
  link: string | null;
  history: boolean;
  purchase: boolean;
  draft: boolean;
  icon: "lock" | "file" | "person";
  label: string;
}

function titleOf(e: ChatEntity): string {
  const number = e.number ?? "";
  if (e.kind === "customer") {
    return e.customer_name
      ? t("chat.sources.customer", { name: e.customer_name })
      : t("chat.sources.customerUnknown");
  }
  if (e.kind === "supplier") {
    return e.supplier_name
      ? t("chat.sources.supplier", { name: e.supplier_name })
      : t("chat.sources.supplierUnknown");
  }
  const type = e.kind === "quote" || e.kind === "invoice" ? e.kind : e.document_type;
  if (!type) return number || t("chat.sources.document");
  const key = TITLES[type];
  return number ? t(`chat.sources.${key}`, { number }) : t(`chat.sources.${key}NoNumber`);
}

const TITLES: Record<NonNullable<ChatEntity["document_type"]>, string> = {
  invoice: "invoice",
  quote: "quote",
  delivery_note: "deliveryNote",
  offer: "offer",
};

const LINKS: Partial<Record<ChatEntity["kind"], (id: string) => string>> = {
  document: (id) => `/documentos/${id}`,
  purchase: (id) => `/documentos/${id}`,
  invoice: (id) => `/facturas/${id}`,
  quote: (id) => `/presupuestos/${id}`,
};

const rows = computed<Row[]>(() =>
  shown.value.map((e) => {
    const party = e.kind === "customer" || e.kind === "supplier";
    const name = e.kind === "purchase" ? e.supplier_name : e.customer_name;
    const detail = party ? "" : [name ?? "", formatDate(e.issue_date)].filter(Boolean).join(" · ");
    const history = e.kind === "document";
    const purchase = e.kind === "purchase";
    const draft = e.kind === "quote" && e.quote_status === "draft";
    const title = titleOf(e);
    return {
      id: `${e.kind}-${e.id}`,
      title,
      detail,
      link: LINKS[e.kind]?.(e.id) ?? null,
      history,
      purchase,
      draft,
      icon: party ? "person" : e.kind === "invoice" ? "lock" : "file",
      label: [
        title,
        detail.replace(" · ", ", "),
        history ? t("chat.sources.history") : "",
        purchase ? t("documents.purchase.badge") : "",
        draft ? t("chat.sources.draft") : "",
      ]
        .filter(Boolean)
        .join(", "),
    };
  }),
);

const ICONS = {
  lock: "M6 8V6a4 4 0 1 1 8 0v2h.5A1.5 1.5 0 0 1 16 9.5v7a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 4 16.5v-7A1.5 1.5 0 0 1 5.5 8H6Zm2 0h4V6a2 2 0 1 0-4 0v2Z",
  file: "M5 3a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.4a2 2 0 0 0-.6-1.4l-3.4-3.4A2 2 0 0 0 11.6 3H5Zm2 8a1 1 0 0 1 1-1h4a1 1 0 1 1 0 2H8a1 1 0 0 1-1-1Zm1 3a1 1 0 1 1 0-2h4a1 1 0 1 1 0 2H8Z",
  person: "M10 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm-6 7a6 6 0 0 1 12 0 1 1 0 0 1-1 1H5a1 1 0 0 1-1-1Z",
} as const;
</script>

<template>
  <section :aria-label="t('chat.sources.title')" class="flex flex-col gap-2">
    <h3 class="text-sm font-medium text-muted">{{ t("chat.sources.title") }}</h3>
    <ul :id="listId" class="m-0 flex list-none flex-col gap-1 p-0">
      <li v-for="row in rows" :key="row.id" data-testid="source">
        <RouterLink
          v-if="row.link"
          :to="row.link"
          :aria-label="row.label"
          class="focus-ring flex min-h-11 items-center gap-3 rounded-md px-2 py-2 no-underline hover-hover:hover:bg-surface-alt"
        >
          <svg
            class="h-5 w-5 shrink-0 text-muted"
            viewBox="0 0 20 20"
            fill="currentColor"
            aria-hidden="true"
          >
            <path :d="ICONS[row.icon]" />
          </svg>
          <span class="flex min-w-0 flex-1 flex-col break-words" aria-hidden="true">
            <span class="text-primary underline">{{ row.title }}</span>
            <span v-if="row.detail" class="num text-sm text-muted">{{ row.detail }}</span>
            <span v-if="row.history" class="mt-1"
              ><BaseBadge tone="neutral">{{ t("chat.sources.history") }}</BaseBadge></span
            >
            <span v-if="row.purchase" class="mt-1"
              ><BaseBadge tone="progress" icon="cart">{{
                t("documents.purchase.badge")
              }}</BaseBadge></span
            >
            <span v-if="row.draft" class="mt-1"
              ><BaseBadge tone="draft">{{ t("chat.sources.draft") }}</BaseBadge></span
            >
          </span>
          <svg
            class="h-5 w-5 shrink-0 text-primary"
            viewBox="0 0 20 20"
            fill="currentColor"
            aria-hidden="true"
          >
            <path
              fill-rule="evenodd"
              d="M7.3 5.3a1 1 0 0 1 1.4 0l4 4a1 1 0 0 1 0 1.4l-4 4a1 1 0 0 1-1.4-1.4L10.6 10 7.3 6.7a1 1 0 0 1 0-1.4Z"
              clip-rule="evenodd"
            />
          </svg>
        </RouterLink>
        <div v-else class="flex min-h-11 items-center gap-3 px-2 py-2 text-text">
          <svg
            class="h-5 w-5 shrink-0 text-muted"
            viewBox="0 0 20 20"
            fill="currentColor"
            aria-hidden="true"
          >
            <path :d="ICONS[row.icon]" />
          </svg>
          <span class="flex min-w-0 flex-1 flex-col break-words">
            <span>{{ row.title }}</span>
            <span v-if="row.detail" class="num text-sm text-muted">{{ row.detail }}</span>
            <span v-if="row.draft" class="mt-1"
              ><BaseBadge tone="draft">{{ t("chat.sources.draft") }}</BaseBadge></span
            >
          </span>
        </div>
      </li>
    </ul>
    <div v-if="hasMore">
      <BaseButton
        variant="secondary"
        :aria-expanded="expanded"
        :aria-controls="listId"
        @click="expanded = !expanded"
      >
        {{ t("chat.sources.more", { count: sources.length }) }}
      </BaseButton>
    </div>
    <p v-if="truncated" class="text-sm text-muted">{{ t("chat.sources.truncated") }}</p>
  </section>
</template>
