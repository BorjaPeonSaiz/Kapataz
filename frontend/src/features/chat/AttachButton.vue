<script setup lang="ts">
// «Adjuntar» del chat (docs/10 §9, C8). El agente no ve lo adjuntado: en el móvil abre la cámara y
// las fotos siguen en Documentos; en el escritorio lleva allí, donde se sube todo.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import PhotoInput from "@/features/documents/PhotoInput.vue";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { useDocumentsStore } from "@/stores/documents";

defineProps<{ disabled?: boolean }>();

const { t } = useI18n();
const router = useRouter();
const documents = useDocumentsStore();
const wide = useMediaQuery("(min-width: 640px)");
const photos = ref<InstanceType<typeof PhotoInput> | null>(null);

function attach() {
  if (wide.value) void router.push({ name: "documents" });
  else photos.value?.open();
}
function onPhotos(files: File[]) {
  documents.handOverPhotos(files);
  void router.push({ name: "documents" });
}
</script>

<template>
  <button
    type="button"
    :aria-label="t('chat.attach')"
    :disabled="disabled"
    data-testid="attach-button"
    class="focus-ring inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full border-2 border-border-strong bg-transparent text-text hover-hover:hover:bg-surface-alt disabled:cursor-not-allowed disabled:opacity-60"
    @click="attach"
  >
    <svg
      class="h-6 w-6"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path
        d="m21 11.5-8.5 8.5a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"
      />
    </svg>
  </button>
  <PhotoInput ref="photos" @photos="onPhotos" />
</template>
