<script setup lang="ts">
// Un documento del listado (docs/05 §3.3, docs/10 §4 y §5). El que no tiene nada que mirar enseña
// su resumen y se confirma sin abrirlo (D3); los demás son un enlace a su revisión.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseBadge from "@/components/base/BaseBadge.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { formatDate, formatMoney } from "@/lib/format";
import type { DocumentSummary } from "./api";
import { isSupplierKind } from "./kinds";
import { needsNewPhoto, statusTone } from "./status";

export type RowAction = "confirm" | "undo" | "reopen";

const props = defineProps<{
  document: DocumentSummary;
  /** Confirmado desde aquí: la fila se queda con «Deshacer». */
  confirmed?: boolean;
  /** Cambió mientras se miraba su resumen: ya no se confirma sin abrirlo. */
  mustReview?: boolean;
  readOnly?: boolean;
  busy?: boolean;
  error?: string;
}>();
const emit = defineEmits<{ act: [action: RowAction] }>();

const { t } = useI18n();
const to = computed(() => ({ name: "document-review", params: { id: props.document.id } }));
const quick = computed(
  () => !props.confirmed && (props.mustReview || (props.document.quick_confirm && !props.readOnly)),
);
const card = computed(() => props.document.card);
const who = computed(() =>
  [card.value?.issuer, card.value?.number, formatDate(card.value?.issue_date)]
    .filter(Boolean)
    .join(" · "),
);
</script>

<template>
  <component
    :is="quick || confirmed ? 'div' : RouterLink"
    v-bind="
      quick || confirmed
        ? {}
        : { to, 'aria-label': t('documents.list.open', { name: document.filename }) }
    "
    class="flex flex-col gap-3 rounded-md border border-border bg-surface p-3"
    :class="quick || confirmed ? '' : 'focus-ring min-h-14 justify-center'"
    :data-row="document.id"
  >
    <span class="flex items-center justify-between gap-3">
      <span class="flex min-w-0 flex-col">
        <span class="flex items-center gap-1.5 text-text">
          <template v-if="document.origin === 'photo'">
            <svg
              class="h-5 w-5 shrink-0 text-muted"
              viewBox="0 0 20 20"
              fill="currentColor"
              aria-hidden="true"
              data-testid="photo-icon"
            >
              <path
                fill-rule="evenodd"
                d="M7.2 3a1 1 0 0 0-.8.4L5.3 5H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-1.3l-1.1-1.6a1 1 0 0 0-.8-.4H7.2ZM10 14a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm0-2a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"
              />
            </svg>
            <span class="sr-only">{{ t("documents.list.photo") }}</span>
          </template>
          <span class="min-w-0 break-words">{{ document.filename }}</span>
        </span>
        <span class="text-sm text-muted">
          <template v-if="document.kind">{{ t(`documents.kind.${document.kind}`) }} · </template
          >{{ t("documents.list.uploadedAt", { date: formatDate(document.uploaded_at) }) }}
          <template v-if="document.review_reason_count">
            ·
            {{
              t(
                "documents.upload.reviewCount",
                { count: document.review_reason_count },
                document.review_reason_count,
              )
            }}
          </template>
        </span>
      </span>
      <span class="flex shrink-0 flex-col items-end gap-1">
        <BaseBadge v-if="confirmed && document.status === 'approved'" tone="success" icon="check">
          {{ t("documents.quick.confirmed") }}
        </BaseBadge>
        <BaseBadge v-else-if="needsNewPhoto(document)" tone="warning">
          {{ t("documents.status.retakePhoto") }}
        </BaseBadge>
        <BaseBadge v-else :tone="statusTone(document.status)">
          {{ t(`documents.status.${document.status}`) }}
        </BaseBadge>
        <BaseBadge
          v-if="document.status === 'approved' && isSupplierKind(document.kind)"
          tone="progress"
          icon="cart"
        >
          {{ t("documents.purchase.badge") }}
        </BaseBadge>
      </span>
    </span>

    <template v-if="quick || confirmed">
      <span v-if="card" class="flex flex-col text-text" data-testid="quick-summary">
        <!-- La clase, en palabras: es lo que más daño hace si está mal (RN-14). -->
        <strong v-if="document.kind">{{ t(`documents.kind.${document.kind}`) }}</strong>
        <span class="break-words">{{ who }}</span>
        <span v-if="card.total" class="num text-lg">{{ formatMoney(card.total) }}</span>
      </span>
      <p v-if="mustReview && !confirmed" role="status" class="text-sm text-text">
        {{ t("errors.problem.quickConfirmNotAllowed") }}
      </p>
      <p v-if="error" role="alert" class="text-danger">{{ error }}</p>
      <span class="flex flex-wrap gap-2">
        <BaseButton
          v-if="quick && !mustReview"
          write
          :loading="busy"
          :aria-label="t('documents.quick.confirmName', { name: document.filename })"
          @click="emit('act', 'confirm')"
        >
          {{ t("documents.quick.confirm") }}
        </BaseButton>
        <BaseButton
          v-if="confirmed && !readOnly"
          write
          variant="secondary"
          :loading="busy"
          data-action="revert"
          @click="emit('act', document.status === 'approved' ? 'undo' : 'reopen')"
        >
          {{
            document.status === "approved"
              ? t("documents.action.undo")
              : t("documents.action.reopen")
          }}
        </BaseButton>
        <LinkButton
          v-if="!confirmed"
          :to="to"
          variant="secondary"
          :aria-label="t('documents.quick.reviewName', { name: document.filename })"
        >
          {{ t("documents.quick.review") }}
        </LinkButton>
      </span>
    </template>
  </component>
</template>
