<script setup lang="ts">
// Tarjeta de un motivo de revisión (docs/05 §5.1): qué pasa, qué hace falta según la gravedad
// y, si procede, la casilla «Lo dejo así».
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import type { ReviewReason } from "./api";
import { reasonText, type FieldLabels } from "./reasons";

const props = defineProps<{
  reason: ReviewReason;
  /** Número de la marca del campo, si lo tiene. */
  n?: number | null;
  /** Páginas donde está el contenido sospechoso (`suspicious_content[].page`). */
  page?: number | null;
  /** Aceptar el motivo tal cual (solo `needs_acknowledgment`). */
  acknowledged?: boolean;
  /** Cuántos avisos del documento comparten este código (la casilla vale para todos). */
  keepCount?: number;
  /** Solo la primera tarjeta de cada código lleva la casilla. */
  showKeep?: boolean;
  /** Etiquetas de los campos de la extracción, por ruta. */
  labels?: FieldLabels;
  readonly?: boolean;
  /** Resaltado tras un 409 que lo cita como pendiente. */
  pending?: boolean;
}>();
defineEmits<{ goTo: []; "update:acknowledged": [value: boolean] }>();

const { t, te } = useI18n();
const suspicious = computed(() => props.reason.code === "contenido_sospechoso");
/** Se resuelve eligiendo la clase, no mirando un campo (RN-14). */
const uncertain = computed(() => props.reason.code === "emisor_dudoso");
const duplicate = computed(() => props.reason.code === "posible_duplicado");
const tone = computed(() =>
  suspicious.value || props.reason.severity !== "informative" ? "warning" : "info",
);
const canKeep = computed(
  () =>
    props.reason.severity === "needs_acknowledgment" && !props.readonly && props.showKeep !== false,
);
const keepLabel = computed(() => {
  const many = (props.keepCount ?? 1) > 1;
  const params = { count: props.keepCount ?? 1 };
  if (suspicious.value) {
    return many
      ? t("documents.reason.contenido_sospechosoKeepAll", params)
      : t("documents.reason.contenido_sospechosoKeep");
  }
  // Solo puede haber uno: no es una cuenta que se deja, es otro papel.
  if (duplicate.value) return t("documents.reason.posible_duplicadoKeep");
  return many ? t("documents.review.keepAll", params) : t("documents.review.keep");
});
</script>

<template>
  <BaseAlert
    :tone="tone"
    :title="t(`documents.review.severity.${reason.severity}`)"
    quiet
    :class="pending ? 'outline outline-2 outline-danger' : ''"
    :data-reason="reason.code"
  >
    <p>
      <span v-if="n" class="mr-1 font-semibold">{{ n }}.</span
      >{{ reasonText(t, te, reason, labels) }}
      <slot />
    </p>
    <template #actions>
      <label v-if="canKeep" class="flex min-h-[44px] items-center gap-2 text-text">
        <input
          type="checkbox"
          class="h-5 w-5"
          :checked="acknowledged"
          @change="$emit('update:acknowledged', ($event.target as HTMLInputElement).checked)"
        />
        {{ keepLabel }}
      </label>
      <slot v-if="duplicate" name="link" />
      <BaseButton v-else variant="secondary" @click="$emit('goTo')">
        {{
          uncertain
            ? t("documents.review.chooseKind")
            : suspicious && page
              ? t("documents.review.seeOnPage", { page })
              : t("documents.review.goToField")
        }}
      </BaseButton>
    </template>
  </BaseAlert>
</template>
