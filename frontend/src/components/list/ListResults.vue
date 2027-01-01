<script setup lang="ts" generic="T extends { id: string }">
// Los resultados de un listado paginado (docs/07 §4, docs/08 §7): cuántos hay, el esqueleto, los
// fallos con su reintento, el vacío (sin nada, por el filtro o por la búsqueda) y «Ver más».
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { online } from "@/lib/online";
import type { CursorList } from "./useCursorList";
import SupportText from "@/components/base/SupportText.vue";

const props = defineProps<{
  list: CursorList<T>;
  /** De dónde salen los textos: `quotes.list`, `invoices.list`… */
  scope: string;
  /** Cuántos hay con el filtro y la búsqueda actuales; `null` si aún no se sabe. */
  total: number | null;
  offlineText: string;
  emptyKind: "none" | "filter" | "search";
  /** Qué se dice cuando el filtro no tiene nada. */
  emptyFilterText: string;
  query: string;
}>();
const emit = defineEmits<{ retry: []; showAll: []; clearSearch: [] }>();
defineSlots<{
  default(props: { item: T }): unknown;
  /** Cuando no hay nada de nada: el título y por dónde empezar. */
  empty(): unknown;
}>();
const { t } = useI18n();

const label = (key: string) => t(`${props.scope}.${key}`);
const listEl = ref<HTMLElement | null>(null);
const skeleton = computed(() => props.list.loading.value && !props.list.loaded.value);
const countText = computed(() =>
  props.list.loaded.value && props.total !== null
    ? t(`${props.scope}.count`, { count: props.total }, props.total)
    : "",
);

// Al volver la red se carga lo que faltaba. Con elementos a la vista, no: volvería a la primera
// página.
watch(online, (now) => {
  if (now && props.list.problem.value === "offline" && !props.list.items.value.length) {
    emit("retry");
  }
});

async function loadMore() {
  const before = props.list.items.value.length;
  await props.list.more();
  await nextTick();
  // El foco se queda en «Ver más» si sigue ahí; si desaparece, pasa al primer elemento nuevo.
  if (!props.list.nextCursor.value) {
    listEl.value?.children[before]?.querySelector<HTMLElement>("a, button")?.focus();
  }
}
</script>

<template>
  <p class="sr-only" role="status" aria-live="polite" aria-atomic="true">
    {{ skeleton ? label("loading") : countText }}
  </p>
  <p v-if="countText && !list.empty.value" class="text-sm text-muted" aria-hidden="true">
    {{ countText }}
  </p>

  <BaseAlert v-if="list.problem.value === 'offline'" tone="warning" :title="offlineText">
    <template #actions>
      <BaseButton variant="secondary" @click="emit('retry')">{{ label("retry") }}</BaseButton>
    </template>
  </BaseAlert>
  <BaseAlert v-else-if="list.problem.value" tone="danger" :title="label('error.title')">
    <SupportText :text="label('error.body')" />
    <template #actions>
      <BaseButton variant="secondary" @click="emit('retry')">{{ label("retry") }}</BaseButton>
    </template>
  </BaseAlert>

  <ul v-if="skeleton" :aria-busy="true" class="flex flex-col gap-2" data-testid="skeleton">
    <li
      v-for="n in 5"
      :key="n"
      class="h-20 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
    />
  </ul>

  <section v-else-if="list.empty.value" class="flex flex-col items-center gap-3 py-8 text-center">
    <slot v-if="emptyKind === 'none'" name="empty" />
    <template v-else-if="emptyKind === 'filter'">
      <p class="text-text">{{ emptyFilterText }}</p>
      <BaseButton variant="secondary" @click="emit('showAll')">
        {{ label("empty.showAll") }}
      </BaseButton>
    </template>
    <template v-else>
      <p class="text-text">{{ t(`${scope}.empty.search`, { query }) }}</p>
      <BaseButton variant="secondary" @click="emit('clearSearch')">
        {{ label("empty.searchClear") }}
      </BaseButton>
    </template>
  </section>

  <ul
    v-else-if="list.items.value.length"
    ref="listEl"
    class="flex flex-col gap-2"
    :aria-label="label('results')"
    :aria-busy="list.loading.value || undefined"
  >
    <li v-for="item in list.items.value" :key="item.id"><slot :item="item" /></li>
  </ul>

  <BaseButton
    v-if="list.nextCursor.value"
    variant="secondary"
    :loading="list.loadingMore.value"
    @click="loadMore"
  >
    {{ label("more") }}
  </BaseButton>
</template>
