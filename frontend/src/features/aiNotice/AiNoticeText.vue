<script setup lang="ts">
// El texto del aviso de IA (docs/02, «Microcopias clave»). Si cambia lo que dice, cambia también
// `AI_NOTICE_VERSION` (stores/aiNotice.ts dice dónde): hay que volver a aceptarlo.
import { useI18n } from "vue-i18n";

const { t } = useI18n();
</script>

<template>
  <div class="flex flex-col gap-2 text-text">
    <p>{{ t("aiNotice.what") }}</p>
    <p>{{ t("aiNotice.masked") }}</p>
    <p>{{ t("aiNotice.files") }}</p>
    <p>{{ t("aiNotice.storage") }}</p>
    <p>{{ t("aiNotice.amounts") }}</p>
    <p>{{ t("aiNotice.contact") }}</p>
  </div>
</template>
