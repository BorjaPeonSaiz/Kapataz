<script setup lang="ts">
// Origen del precio de una línea (RN-06), siempre visible y sin pulsar. Si la persona lo ha
// cambiado a mano, conserva el rastro: «Cambiado por ti. Antes: …». El icono es decorativo; el
// texto es parte del nombre accesible de la línea.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import type { PriceSource, ReplacedProposal } from "./api";
import { changedText, excludedText, isUnpriced, originText } from "./origin";

const props = defineProps<{ source: PriceSource; replaced?: ReplacedProposal | null }>();
const { t } = useI18n();

const warn = computed(() => isUnpriced(props.source));
const text = computed(() =>
  props.replaced ? changedText(t, props.replaced) : originText(t, props.source),
);
const excluded = computed(() => (props.replaced ? "" : excludedText(t, props.source)));

// Solo es enlace cuando hay una vista a la que ir: un presupuesto de la app o un documento del
// histórico. Las facturas emitidas con Kapataz y el catálogo se citan como texto.
const link = computed(() => {
  const s = props.source;
  if (props.replaced || s.kind !== "similar_quote" || !s.reference_id) return null;
  if (s.reference_kind === "quote") return { name: "quote", params: { id: s.reference_id } };
  if (s.reference_kind === "historical_quote") {
    return { name: "document-review", params: { id: s.reference_id } };
  }
  return null;
});
// «Precio puesto por ti» no lleva icono (docs/07 §5.5).
const showIcon = computed(() => props.replaced || props.source.kind !== "manual");
</script>

<template>
  <p
    class="flex items-start gap-1 text-sm"
    :class="warn ? 'text-warning' : 'text-muted'"
    data-testid="price-origin"
    :data-kind="replaced ? 'changed' : source.kind"
  >
    <svg
      v-if="showIcon"
      class="mt-0.5 h-4 w-4 shrink-0"
      viewBox="0 0 20 20"
      fill="currentColor"
      aria-hidden="true"
      :data-icon="warn ? 'warning' : 'info'"
    >
      <path
        v-if="warn"
        d="M8.3 3.2a2 2 0 0 1 3.4 0l5.5 9.6A2 2 0 0 1 15.5 16h-11a2 2 0 0 1-1.7-3.2l5.5-9.6ZM10 7a1 1 0 0 0-1 1v3a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1Zm0 7.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
      />
      <path
        v-else
        d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v1a1 1 0 1 1-2 0V7Zm0 4a1 1 0 1 1 2 0v3a1 1 0 1 1-2 0v-3Z"
      />
    </svg>
    <span class="min-w-0 break-words">
      <RouterLink v-if="link" :to="link" class="focus-ring">{{ text }}</RouterLink>
      <template v-else>{{ text }}</template>
      <template v-if="excluded"> · {{ excluded }}</template>
    </span>
  </p>
</template>
