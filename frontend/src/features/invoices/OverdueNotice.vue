<script setup lang="ts">
// Aviso de vencidas (RF-FA-14, CA-FA-10 y 11): cuántas facturas y cuánto suma lo vencido, no su
// total, con un enlace al filtro. Sale arriba del listado y, en una línea, sobre el chat vacío,
// que es donde se abre la app. Sin vencidas, o si no se puede leer, no se ve nada.
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { formatMoney } from "@/lib/format";
import { getOverdue, type Overdue } from "./api";

defineProps<{ compact?: boolean }>();
const { t } = useI18n();
const overdue = ref<Overdue | null>(null);

onMounted(async () => {
  const r = await getOverdue();
  if (r.ok && r.data.count > 0) overdue.value = r.data;
});
</script>

<template>
  <div
    v-if="overdue"
    role="status"
    class="flex flex-wrap items-center justify-between gap-2 rounded-md border-l-4 border-danger bg-danger-bg text-text"
    :class="compact ? 'px-3 py-2 text-sm' : 'p-4'"
    data-testid="overdue-notice"
  >
    <span class="flex items-center gap-2 font-semibold">
      <svg
        class="h-5 w-5 shrink-0 text-danger"
        viewBox="0 0 20 20"
        fill="currentColor"
        aria-hidden="true"
      >
        <path
          fill-rule="evenodd"
          d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm1-12a1 1 0 1 0-2 0v4a1 1 0 0 0 .3.7l2.5 2.5a1 1 0 0 0 1.4-1.4L11 9.6V6Z"
        />
      </svg>
      {{
        t(
          "invoices.overdue.notice",
          { count: overdue.count, amount: formatMoney(overdue.amount) },
          overdue.count,
        )
      }}
    </span>
    <RouterLink
      :to="{ name: 'invoices', query: { estado: 'overdue' } }"
      class="focus-ring inline-flex min-h-11 items-center rounded-full px-3 font-semibold text-danger"
    >
      {{ t("invoices.overdue.see", overdue.count) }}
    </RouterLink>
  </div>
</template>
