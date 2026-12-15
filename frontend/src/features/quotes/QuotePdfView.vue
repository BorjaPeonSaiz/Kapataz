<script setup lang="ts">
// /presupuestos/:id/pdf: la vista previa del PDF y compartir son de la fase 2.4 (docs/07 §6). Aquí
// solo queda la ruta preparada, para que «Vista previa» y «Ver PDF» ya lleven a algún sitio.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import LinkButton from "@/components/base/LinkButton.vue";

const { t } = useI18n();
const route = useRoute();
const id = computed(() => String(route.params.id));
</script>

<template>
  <main id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4">
    <h1 class="font-display text-2xl text-text">{{ t("quotes.pdf.title") }}</h1>
    <p class="text-text">{{ t("quotes.pdf.pending") }}</p>
    <LinkButton :to="{ name: 'quote', params: { id } }" variant="secondary">
      {{ t("quotes.pdf.back") }}
    </LinkButton>
  </main>
</template>
