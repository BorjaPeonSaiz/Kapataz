<script setup lang="ts">
// Historial de versiones (docs/07 §7.3): la más nueva primero; cada fila es un enlace de 56 px a
// esa versión. Plegado con una sola versión, abierto con varias.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import { formatDate, formatMoney } from "@/lib/format";
import type { Quote } from "./api";
import QuoteStatusBadge from "./QuoteStatusBadge.vue";
import { versionDisplayState } from "./status";

const props = defineProps<{ quote: Quote }>();
const { t } = useI18n();

const open = ref(props.quote.versions.length > 1);
const ordered = () => [...props.quote.versions].sort((a, b) => b.version - a.version);
// «Vigente» es la última enviada (la que vio el cliente); si no hay ninguna, no hay vigente.
const isCurrent = (n: number) => props.quote.in_force_version === n;
const dateOf = (v: { sent_at: string | null; created_at: string }) =>
  formatDate(v.sent_at ?? v.created_at);
</script>

<template>
  <BaseDisclosure
    v-model="open"
    :label="`${t('quotes.versions.title')} (${quote.versions.length})`"
  >
    <ol class="flex flex-col gap-2" data-testid="versions">
      <li v-for="v in ordered()" :key="v.version">
        <RouterLink
          :to="{ name: 'quote-version', params: { id: quote.id, n: v.version } }"
          class="focus-ring flex min-h-14 flex-wrap items-center justify-between gap-2 rounded-md border border-border-strong bg-surface p-3 no-underline"
        >
          <span class="flex flex-wrap items-center gap-2">
            <span class="font-semibold text-text">{{
              t("quotes.versions.item", { n: v.version })
            }}</span>
            <QuoteStatusBadge :state="versionDisplayState(quote, v)" />
            <span v-if="isCurrent(v.version)" class="text-sm font-semibold text-text">
              {{ t("quotes.versionCurrent") }}
            </span>
          </span>
          <span class="num flex items-baseline gap-3 text-text">
            <span class="text-sm text-muted">{{ dateOf(v) }}</span>
            {{
              v.total === null
                ? t("quotes.list.withoutVat", { amount: formatMoney(v.base) })
                : formatMoney(v.total)
            }}
          </span>
        </RouterLink>
      </li>
    </ol>
  </BaseDisclosure>
</template>
