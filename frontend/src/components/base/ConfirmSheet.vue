<script setup lang="ts">
// Hoja de confirmación (docs/05 §5.4 y §5.2, docs/07 §13): foco inicial en la acción segura,
// Escape cancela, el foco queda atrapado dentro y vuelve al elemento que la abrió al cerrarse.
// La ranura por defecto admite contenido propio (listas, resúmenes, campos); la ranura `confirm`,
// el texto del botón de confirmar con marcas propias (un número que no se parte).
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import { online } from "@/lib/online";

const props = defineProps<{
  title: string;
  body?: string;
  confirmLabel: string;
  cancelLabel: string;
  /** Acción intermedia opcional (p. ej. «Guardar» entre «Salir sin guardar» y «Seguir editando»). */
  extraLabel?: string;
  danger?: boolean;
  /** Emitir: cabecera en tinta y botón `fiscal` (docs/08 §1). */
  fiscal?: boolean;
  /** El botón de confirmar no se puede pulsar; `disabledReason` dice por qué (aria-describedby). */
  confirmDisabled?: boolean;
  disabledReason?: string;
  /** La confirmación está en curso: no se repite ni se cancela, porque la petición ya ha salido. */
  loading?: boolean;
  /** Hay que leerla antes de contestar: el foco empieza en el título, y una hoja larga, por arriba. */
  readFirst?: boolean;
  /** Confirmar escribe en el servidor: sin conexión no se puede, y la hoja lo dice (RF-MO-03). */
  write?: boolean;
  /** Lo mismo para la acción intermedia, cuando confirmar no escribe («Guardar» al salir). */
  extraWrite?: boolean;
}>();
const emit = defineEmits<{ confirm: []; cancel: []; extra: [] }>();

const { t } = useI18n();
const offline = computed(() => props.write && !online.value);
const extraOffline = computed(() => (props.write || props.extraWrite) && !online.value);
const confirmBlocked = computed(() => props.confirmDisabled || offline.value);
const blockedReason = computed(() => {
  if (offline.value) return t("pwa.offline.needed");
  if (extraOffline.value) return t("pwa.offline.neededToSave");
  return props.confirmDisabled ? props.disabledReason : undefined;
});

const FOCUSABLE =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// El elemento que tenía el foco al abrirse la hoja (el botón que la abrió).
const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;

// Puede haber dos hojas a la vez (el aviso de IA sobre otra): cada una con su título.
const titleId = `sheet-title-${useId()}`;
const root = ref<HTMLElement | null>(null);
const heading = ref<HTMLElement | null>(null);
const cancel = ref<InstanceType<typeof BaseButton> | null>(null);

onMounted(async () => {
  await nextTick();
  const start = props.readFirst ? heading.value : (cancel.value?.$el as HTMLElement | undefined);
  start?.focus();
});
onBeforeUnmount(() => {
  if (opener?.isConnected) opener.focus();
});

function onCancel() {
  if (!props.loading) emit("cancel");
}

function onTab(event: KeyboardEvent) {
  const nodes = [...(root.value?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])];
  if (nodes.length === 0) {
    event.preventDefault();
    return;
  }
  const first = nodes[0]!;
  const last = nodes[nodes.length - 1]!;
  const current = document.activeElement;
  const inside = current instanceof HTMLElement && root.value?.contains(current);
  if (event.shiftKey && (current === first || current === heading.value || !inside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (current === last || !inside)) {
    event.preventDefault();
    first.focus();
  }
}

// Intro dentro de un campo de la hoja no confirma: solo se confirma con el botón.
function onEnter(event: KeyboardEvent) {
  const target = event.target;
  if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement) {
    event.preventDefault();
  }
}
</script>

<template>
  <div
    class="fixed inset-0 z-50 flex items-end justify-center bg-text/40 p-4 sm:items-center"
    @keydown.esc="onCancel"
    @keydown.tab="onTab"
    @keydown.enter="onEnter"
  >
    <div
      ref="root"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="max-h-full w-full max-w-md overflow-y-auto rounded-lg bg-surface p-5 shadow-3"
    >
      <h2
        :id="titleId"
        ref="heading"
        :tabindex="readFirst ? -1 : undefined"
        class="font-display text-xl outline-none"
        :class="
          fiscal ? '-mx-5 -mt-5 rounded-t-lg bg-issued px-5 py-4 text-on-issued' : 'text-text'
        "
      >
        {{ title }}
      </h2>
      <p v-if="body" class="mt-2 text-text">{{ body }}</p>
      <div v-if="$slots.default" class="mt-3 text-text"><slot /></div>
      <div class="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <BaseButton ref="cancel" variant="secondary" :disabled="loading" @click="onCancel">
          {{ cancelLabel }}
        </BaseButton>
        <BaseButton
          v-if="extraLabel"
          variant="secondary"
          :disabled="loading || extraOffline"
          :aria-describedby="extraOffline ? 'sheet-disabled-reason' : undefined"
          @click="emit('extra')"
        >
          {{ extraLabel }}
        </BaseButton>
        <BaseButton
          :variant="fiscal ? 'fiscal' : danger ? 'danger' : 'primary'"
          :loading="loading"
          :disabled="confirmBlocked"
          :aria-describedby="confirmBlocked && blockedReason ? 'sheet-disabled-reason' : undefined"
          data-testid="sheet-confirm"
          @click="emit('confirm')"
        >
          <slot name="confirm">{{ confirmLabel }}</slot>
        </BaseButton>
      </div>
      <p
        v-if="blockedReason"
        id="sheet-disabled-reason"
        class="mt-2 text-sm text-muted sm:text-right"
      >
        {{ blockedReason }}
      </p>
    </div>
  </div>
</template>
