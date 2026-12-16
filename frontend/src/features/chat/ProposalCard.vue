<script setup lang="ts">
// Tarjeta de una propuesta del asistente (docs/07 §8; RF-PR-03, RN-04, RN-06). Todo lo que
// enseña sale de la carga firmada del servidor o de los textos de la app: el texto del modelo no
// llega aquí. Solo sus botones confirman o descartan.
import { computed, nextTick, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import AmountTable, { type AmountRow } from "@/components/base/AmountTable.vue";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import type { PriceSource } from "@/features/quotes/api";
import PriceOrigin from "@/features/quotes/PriceOrigin.vue";
import { formatMoney, formatTime } from "@/lib/format";
import { useProposal } from "./useProposal";

const VISIBLE_LINES = 5;

const props = defineProps<{ proposalId: string }>();
/** Frase para la única región `status` del chat. */
const emit = defineEmits<{ announce: [text: string] }>();
const { t } = useI18n();

const { action, state, working, failed, waitSeconds, check, decide } = useProposal(
  props.proposalId,
);

const reasonId = `proposal-${useId()}-reason`;
const card = ref<HTMLElement | null>(null);
const heading = ref<HTMLElement | null>(null);

const quote = computed(() => action.value?.quote ?? null);
// Sin carga que enseñar («comprobando», «no disponible») la tarjeta no tiene título propio.
const title = computed(() => quote.value?.title ?? "");
const result = computed(() => (state.value === "created" ? action.value?.result : null));
const number = computed(() => result.value?.number ?? "");

type Row = AmountRow & { source: PriceSource; isMaterial: boolean };
const rows = computed<Row[]>(() =>
  (quote.value?.lines ?? []).map((l) => ({
    id: String(l.position),
    description: l.description,
    quantity: l.quantity,
    unit: l.unit,
    unitPrice: l.unit_price,
    discount: null,
    amount: l.amount,
    source: l.price_source,
    isMaterial: l.is_material,
  })),
);
const first = computed(() => rows.value.slice(0, VISIBLE_LINES));
const rest = computed(() => rows.value.slice(VISIBLE_LINES));
const sourceOf = (row: AmountRow) => (row as Row).source;
const isMaterial = (row: AmountRow) => (row as Row).isMaterial;
const allLines = computed(() =>
  t("chat.proposal.moreLines", { count: rows.value.length }, rows.value.length),
);
const unpriced = computed(() => quote.value?.totals.unpriced_lines ?? 0);

const failedTitle = computed(() => {
  const f = failed.value;
  if (!f) return "";
  if (f.kind === "subscription") return t("errors.problem.subscriptionInactive");
  if (f.kind === "offline") return t("chat.proposal.offline");
  return t(f.verb === "confirm" ? "chat.proposal.error" : "chat.proposal.discardError");
});
const held = computed(() => waitSeconds.value !== null);
const confirmLabel = computed(() => {
  if (working.value === "confirm") return t("chat.proposal.confirming");
  return failed.value?.verb === "confirm" ? t("chat.proposal.retry") : t("chat.proposal.confirm");
});
const discardLabel = computed(() =>
  failed.value?.verb === "discard" ? t("chat.proposal.retry") : t("chat.proposal.discard"),
);

watch(working, (verb) => {
  if (verb === "confirm") emit("announce", t("chat.proposal.confirmingStatus"));
});
// El fallo lo dice su propio aviso: la región queda vacía para poder repetir la frase.
watch([failed, held], ([f, h]) => {
  if (f || h) emit("announce", "");
});

// Se ejecuta antes de repintar: el botón pulsado sigue ahí y se sabe dónde estaba el foco. Al
// restaurar tras recargar (`before` no es «pending») no hay anuncios ni se mueve el foco.
watch(state, async (now, before) => {
  if (before !== "pending") return;
  const active = document.activeElement;
  const inside = !!active && !!card.value?.contains(active);
  // Safari no da el foco a un botón al pulsarlo. Si caducó sola, no se roba desde fuera.
  const follow = inside || (now !== "expired" && (!active || active === document.body));
  if (now === "created") {
    emit("announce", t("chat.proposal.createdStatus", { number: number.value }));
  } else {
    emit("announce", now === "discarded" ? t("chat.proposal.discardedStatus") : "");
  }
  if (!follow) return;
  await nextTick();
  const open = card.value?.querySelector<HTMLElement>("[data-open]");
  (now === "created" ? open : heading.value)?.focus();
});
</script>

<template>
  <!-- Va dentro del registro del chat, pero sin su lectura automática: el aviso lo da la región
       `status`, con una sola frase. -->
  <section
    ref="card"
    role="group"
    aria-live="off"
    :aria-label="title ? t('chat.proposal.group', { title }) : t('chat.proposal.label')"
    :aria-busy="state === 'checking' || !!working || undefined"
    class="flex w-full flex-col gap-3 rounded-md border-2 bg-surface p-4"
    :class="state === 'created' ? 'border-success' : 'border-dashed border-border-strong'"
    data-testid="proposal-card"
    :data-state="state"
  >
    <header class="flex flex-col gap-1">
      <p class="text-sm text-muted">{{ t("chat.proposal.label") }}</p>
      <h3
        v-if="title"
        ref="heading"
        tabindex="-1"
        class="focus-ring break-words text-lg font-semibold text-text"
      >
        {{ title }}
      </h3>
      <p v-if="state === 'pending'" class="text-sm text-muted">
        {{ t("chat.proposal.draftNote") }}
      </p>
    </header>

    <template v-if="state === 'checking'">
      <p class="text-muted">{{ t("chat.proposal.checking") }}</p>
      <div
        class="h-40 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
        aria-hidden="true"
      />
    </template>

    <BaseAlert
      v-else-if="state === 'unreachable'"
      tone="warning"
      :title="t('chat.proposal.unreachable')"
    >
      <template #actions>
        <BaseButton variant="secondary" @click="check">{{ t("chat.proposal.retry") }}</BaseButton>
      </template>
    </BaseAlert>

    <p v-else-if="state === 'gone'" class="text-muted">{{ t("chat.proposal.gone") }}</p>

    <template v-else-if="state === 'created'">
      <p class="flex items-start gap-2 font-semibold text-text">
        <svg
          class="mt-0.5 h-5 w-5 shrink-0 text-success"
          viewBox="0 0 20 20"
          fill="currentColor"
          aria-hidden="true"
        >
          <path
            fill-rule="evenodd"
            d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm3.7-9.3a1 1 0 0 0-1.4-1.4L9 10.6 7.7 9.3a1 1 0 0 0-1.4 1.4l2 2a1 1 0 0 0 1.4 0l4-4Z"
          />
        </svg>
        <span>{{ t("chat.proposal.created", { number }) }}</span>
      </p>
      <p v-if="quote" class="num break-words text-text">
        {{
          t("chat.proposal.createdSummary", {
            customer: quote.customer.name,
            total: formatMoney(quote.totals.base),
          })
        }}
      </p>
      <div v-if="result">
        <LinkButton data-open :to="{ name: 'quote', params: { id: result.id } }">
          {{ t("chat.proposal.open") }}
        </LinkButton>
      </div>
    </template>

    <template v-else-if="state === 'pending' && action && quote">
      <p
        v-if="quote.customer.is_new"
        class="flex items-start gap-2 rounded-md border-l-4 border-primary bg-info-bg p-3 text-sm text-text"
        data-testid="new-customer"
      >
        <svg
          class="mt-0.5 h-4 w-4 shrink-0 text-primary"
          viewBox="0 0 20 20"
          fill="currentColor"
          aria-hidden="true"
        >
          <path
            d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-1-11a1 1 0 1 1 2 0v1a1 1 0 1 1-2 0V7Zm0 4a1 1 0 1 1 2 0v3a1 1 0 1 1-2 0v-3Z"
          />
        </svg>
        <span class="min-w-0 break-words">{{
          t("chat.proposal.newCustomer", { name: quote.customer.name })
        }}</span>
      </p>

      <!-- Lo escribe el modelo y sale en el PDF: se ve antes de confirmar (S7-02). -->
      <p
        v-if="quote.subject"
        class="text-text [overflow-wrap:anywhere]"
        data-testid="proposal-subject"
      >
        {{ t("chat.proposal.subject", { subject: quote.subject }) }}
      </p>

      <AmountTable :rows="first" :caption="t('chat.proposal.lines')">
        <template #origin="{ row }">
          <PriceOrigin :source="sourceOf(row)" />
          <p v-if="isMaterial(row)" class="text-sm text-muted" data-testid="line-material">
            {{ t("chat.proposal.material") }}
          </p>
        </template>
      </AmountTable>
      <BaseDisclosure v-if="rest.length" :label="allLines">
        <AmountTable :rows="rest" :caption="t('chat.proposal.restLines')">
          <template #origin="{ row }">
            <PriceOrigin :source="sourceOf(row)" />
            <p v-if="isMaterial(row)" class="text-sm text-muted" data-testid="line-material">
              {{ t("chat.proposal.material") }}
            </p>
          </template>
        </AmountTable>
      </BaseDisclosure>

      <dl class="flex flex-col gap-1 text-text">
        <div class="flex items-baseline justify-between gap-3">
          <dt>{{ t("quotes.totals.base") }}</dt>
          <dd class="num">{{ formatMoney(quote.totals.base) }}</dd>
        </div>
        <div class="flex items-baseline justify-between gap-3">
          <dt>{{ t("quotes.totals.vatPending") }}</dt>
          <dd class="num text-muted">—</dd>
        </div>
        <div
          class="mt-1 flex items-baseline justify-between gap-3 border-t border-border pt-2 font-semibold"
        >
          <dt>{{ t("quotes.totals.totalNoVat") }}</dt>
          <dd class="num text-lg" data-testid="proposal-total">
            {{ formatMoney(quote.totals.base) }}
          </dd>
        </div>
      </dl>
      <p v-if="unpriced > 0" class="text-sm text-warning" data-testid="unpriced">
        {{ t("chat.proposal.unpriced", { count: unpriced }, unpriced) }}
      </p>

      <p class="text-sm text-muted">
        {{ t("chat.proposal.expires", { time: formatTime(action.expires_at) }) }}
      </p>

      <BaseAlert v-if="failed" tone="danger" :title="failedTitle" />
      <BaseAlert
        v-else-if="held"
        :id="reasonId"
        tone="warning"
        :title="t('chat.proposal.rate', { seconds: waitSeconds })"
      />
      <span v-if="working" :id="reasonId" class="sr-only">{{ t("chat.proposal.busy") }}</span>
      <div class="flex flex-col gap-2 sm:flex-row">
        <BaseButton
          size="lg"
          :loading="working === 'confirm'"
          :disabled="held || working === 'discard'"
          :aria-describedby="held || working === 'discard' ? reasonId : undefined"
          @click="decide('confirm')"
        >
          {{ confirmLabel }}
        </BaseButton>
        <BaseButton
          variant="secondary"
          :loading="working === 'discard'"
          :disabled="held || working === 'confirm'"
          :aria-describedby="held || working === 'confirm' ? reasonId : undefined"
          @click="decide('discard')"
        >
          {{ discardLabel }}
        </BaseButton>
      </div>
    </template>

    <template v-else>
      <p v-if="state === 'discarded'" class="text-muted">{{ t("chat.proposal.discarded") }}</p>
      <BaseAlert
        v-else
        tone="warning"
        :title="t(state === 'stale' ? 'chat.proposal.stale' : 'chat.proposal.expired')"
      />
      <BaseDisclosure v-if="rows.length" :label="allLines">
        <AmountTable :rows="rows" :caption="t('chat.proposal.lines')">
          <template #origin="{ row }"><PriceOrigin :source="sourceOf(row)" /></template>
        </AmountTable>
      </BaseDisclosure>
    </template>
  </section>
</template>
