<script setup lang="ts">
// El total de la barra fija del móvil. Con el IVA pendiente no hay «Total», sino «Total sin IVA».
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { formatMoney } from "@/lib/format";
import type { TotalsFigures } from "./totals";

const props = defineProps<{ totals: TotalsFigures; stale: boolean }>();
const { t } = useI18n();
const pending = computed(() => props.totals.vat_status === "pending");
</script>

<template>
  <p class="flex flex-col" :class="stale ? 'opacity-60' : ''">
    <span class="text-sm text-muted">
      {{ pending ? t("quotes.totals.totalNoVat") : t("quotes.totals.total") }}
    </span>
    <span class="num text-lg font-bold text-text">
      {{ formatMoney(pending ? totals.base : totals.total) }}
    </span>
  </p>
</template>
