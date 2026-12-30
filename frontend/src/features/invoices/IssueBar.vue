<script setup lang="ts">
// Barra fija del borrador: «Guardar», «Vista previa» y «Revisar y emitir». En la cuenta normal no
// se emite: el botón fiscal está, deshabilitado, con el motivo y el camino a la demostración
// (RN-13, CA-FA-09). En solo lectura (RN-12), solo la vista previa.
import { computed, useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import StickyBar from "@/components/base/StickyBar.vue";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import type { IssuePhase } from "./useIssue";

defineProps<{
  invoiceId: string;
  phase: IssuePhase;
  /** Con un conflicto sin resolver no se emite. */
  blocked: boolean;
}>();
const emit = defineEmits<{ review: []; demo: [] }>();
const slots = defineSlots<{
  /** A la izquierda, el total. */
  total?(): unknown;
  /** «Guardar»: cada editor guarda lo suyo. */
  save?(): unknown;
  /** Otra acción principal en lugar de emitir. */
  action?(): unknown;
}>();
const { t } = useI18n();
const store = useQuotesStore();
const session = useSessionStore();

const reasonId = `issue-${useId()}`;
const canIssue = computed(() => session.user?.can_issue === true);
// Función y no `computed`: las ranuras no son reactivas, y la acción de la fase aparece y desaparece.
const demoOnly = () => !canIssue.value && !store.readOnly && !slots.action;
</script>

<template>
  <StickyBar :label="t('invoices.editor.previewBar')" pinned>
    <div class="flex w-full flex-col gap-2">
      <div class="flex flex-wrap items-center justify-end gap-2">
        <slot name="total" />
        <slot name="save" />
        <LinkButton
          :to="{ name: 'invoice-pdf', params: { id: invoiceId } }"
          variant="secondary"
          class="max-sm:!px-4"
        >
          {{ t("invoices.editor.preview") }}
        </LinkButton>
        <slot v-if="slots.action" name="action" />
        <BaseButton
          v-else-if="canIssue && !store.readOnly"
          write
          size="lg"
          :loading="phase === 'loading'"
          :disabled="blocked || phase === 'checking' || phase === 'unknown'"
          data-testid="review-issue"
          @click="emit('review')"
        >
          {{ t("invoices.editor.review") }}
        </BaseButton>
        <BaseButton
          v-else-if="demoOnly()"
          variant="fiscal"
          size="lg"
          disabled
          class="max-sm:!px-4"
          :aria-describedby="reasonId"
          data-testid="issue-disabled"
        >
          {{ t("invoices.issue.title") }}
        </BaseButton>
      </div>
      <p
        v-if="demoOnly()"
        :id="reasonId"
        class="flex flex-wrap items-center justify-end gap-2 text-sm text-text"
      >
        {{ t("invoices.editor.cannotIssue") }}
        <BaseButton variant="ghost" @click="emit('demo')">
          {{ t("invoices.editor.goDemo") }}
        </BaseButton>
      </p>
    </div>
  </StickyBar>
</template>
