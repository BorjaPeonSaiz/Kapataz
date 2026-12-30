<script setup lang="ts">
// Tarjeta de una propuesta del asistente (docs/07 §8, docs/08 §12.1; RF-PR-03, RN-04, RN-06).
// Todo lo que enseña sale de la carga firmada del servidor o de los textos de la app: el texto del
// modelo no llega aquí. Solo sus botones confirman o descartan, y nunca con el botón fiscal:
// ninguna propuesta emite (D5).
import { computed, nextTick, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { formatMoney, formatTime } from "@/lib/format";
import CorrectionProposal from "./CorrectionProposal.vue";
import InvoiceProposal from "./InvoiceProposal.vue";
import PaymentProposal from "./PaymentProposal.vue";
import QuoteProposal from "./QuoteProposal.vue";
import { contentOf, type ProposalTool } from "./proposal";
import { useProposal } from "./useProposal";

// Textos que cambian con la herramienta.
const TEXTS = {
  proponer_presupuesto: {
    note: "chat.proposal.draftNote",
    confirming: "chat.proposal.confirming",
    confirmingStatus: "chat.proposal.confirmingStatus",
    error: "chat.proposal.error",
  },
  proponer_factura: {
    note: "chat.proposal.invoice.note",
    confirming: "chat.proposal.confirming",
    confirmingStatus: "chat.proposal.invoice.confirmingStatus",
    error: "chat.proposal.invoice.error",
  },
  proponer_rectificativa: {
    note: "chat.proposal.invoice.note",
    confirming: "chat.proposal.confirming",
    confirmingStatus: "chat.proposal.correction.confirmingStatus",
    error: "chat.proposal.invoice.error",
  },
  proponer_cobro: {
    note: "chat.proposal.payment.note",
    confirming: "chat.proposal.payment.confirming",
    confirmingStatus: "chat.proposal.payment.confirmingStatus",
    error: "chat.proposal.payment.error",
  },
} as const satisfies Record<ProposalTool, Record<string, string>>;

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

const texts = computed(() => TEXTS[action.value?.tool ?? "proponer_presupuesto"]);
// Sin carga que enseñar («comprobando», «no disponible») la tarjeta no tiene título propio.
const title = computed(() => contentOf(action.value)?.title ?? "");
const result = computed(() => (state.value === "created" ? action.value?.result : null));

type Created = {
  headline: string;
  status: string;
  summary: string;
  open: { label: string; to: { name: string; params: { id: string } } } | null;
};

/** Lo que dice la tarjeta tras confirmar, o solo `gone` si lo creado ya no existe (CA-FA-53). */
const created = computed<Created | { gone: string } | null>(() => {
  const a = action.value;
  const r = result.value;
  if (!a || !r) return null;
  if (!r.exists) {
    return {
      gone: t(
        a.tool === "proponer_presupuesto"
          ? "chat.proposal.quoteGone"
          : "chat.proposal.invoice.gone",
      ),
    };
  }
  const toInvoice = (label: string) =>
    r.invoice_id ? { label, to: { name: "invoice", params: { id: r.invoice_id } } } : null;
  switch (a.tool) {
    case "proponer_presupuesto": {
      const number = r.number ?? "";
      return {
        headline: t("chat.proposal.created", { number }),
        status: t("chat.proposal.createdStatus", { number }),
        summary: a.quote
          ? t("chat.proposal.createdSummary", {
              customer: a.quote.customer.name,
              total: formatMoney(a.quote.totals.base),
            })
          : "",
        open: { label: t("chat.proposal.open"), to: { name: "quote", params: { id: r.id } } },
      };
    }
    case "proponer_factura": {
      const drafts = a.invoice?.drafts ?? [];
      const count = Math.max(drafts.length, 1);
      const customer = a.invoice?.customer.name ?? "";
      return {
        headline: t("chat.proposal.invoice.created", { count }, count),
        status: t("chat.proposal.invoice.createdStatus", { count }, count),
        // Con dos borradores no se suma aquí (RN-02): cada uno enseña su total en su pantalla.
        summary:
          drafts.length === 1
            ? t("chat.proposal.invoice.createdSummary", {
                customer,
                total: formatMoney(drafts[0]!.total),
              })
            : customer,
        open: toInvoice(t("chat.proposal.invoice.open")),
      };
    }
    case "proponer_rectificativa":
      return {
        headline: t("chat.proposal.correction.created"),
        status: t("chat.proposal.correction.createdStatus"),
        summary: a.correction?.invoice.number
          ? t("chat.proposal.correction.createdSummary", { number: a.correction.invoice.number })
          : "",
        open: toInvoice(t("chat.proposal.invoice.open")),
      };
    case "proponer_cobro":
      return {
        headline: t("chat.proposal.payment.created"),
        status: t("chat.proposal.payment.createdStatus"),
        summary: a.payment
          ? t("chat.proposal.payment.createdSummary", {
              amount: formatMoney(a.payment.amount),
              number: a.payment.invoice.number ?? "—",
            })
          : "",
        open: toInvoice(t("chat.proposal.payment.open")),
      };
  }
  return null;
});
const done = computed(() => (created.value && "headline" in created.value ? created.value : null));
const goneText = computed(() =>
  created.value && "gone" in created.value ? created.value.gone : "",
);

const failedTitle = computed(() => {
  const f = failed.value;
  if (!f) return "";
  if (f.kind === "subscription") return t("errors.problem.subscriptionInactive");
  if (f.kind === "offline") return t("chat.proposal.offline");
  if (f.kind === "space") return t("errors.problem.spaceChanged");
  return t(f.verb === "confirm" ? texts.value.error : "chat.proposal.discardError");
});
const held = computed(() => waitSeconds.value !== null);
const confirmLabel = computed(() => {
  if (working.value === "confirm") return t(texts.value.confirming);
  return failed.value?.verb === "confirm" ? t("chat.proposal.retry") : t("chat.proposal.confirm");
});
const discardLabel = computed(() =>
  failed.value?.verb === "discard" ? t("chat.proposal.retry") : t("chat.proposal.discard"),
);

watch(working, (verb) => {
  if (verb === "confirm") emit("announce", t(texts.value.confirmingStatus));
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
    emit("announce", done.value?.status ?? goneText.value);
  } else {
    emit("announce", now === "discarded" ? t("chat.proposal.discardedStatus") : "");
  }
  if (!follow) return;
  await nextTick();
  const open = card.value?.querySelector<HTMLElement>("[data-open]");
  ((now === "created" ? open : null) ?? heading.value)?.focus();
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
    :data-tool="action?.tool"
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
      <p v-if="state === 'pending'" class="text-sm text-muted" data-testid="proposal-note">
        {{ t(texts.note) }}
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
      <p v-if="goneText" class="text-muted" data-testid="proposal-result-gone">{{ goneText }}</p>
      <template v-else-if="done">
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
          <span>{{ done.headline }}</span>
        </p>
        <p v-if="done.summary" class="num break-words text-text">{{ done.summary }}</p>
        <div v-if="done.open">
          <LinkButton data-open :to="done.open.to">{{ done.open.label }}</LinkButton>
        </div>
      </template>
    </template>

    <template v-else-if="state === 'pending' && action">
      <QuoteProposal v-if="action.quote" :quote="action.quote" />
      <InvoiceProposal v-else-if="action.invoice" :invoice="action.invoice" />
      <CorrectionProposal v-else-if="action.correction" :correction="action.correction" />
      <PaymentProposal v-else-if="action.payment" :payment="action.payment" />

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
          write
          size="lg"
          :loading="working === 'confirm'"
          :disabled="held || working === 'discard'"
          :aria-describedby="held || working === 'discard' ? reasonId : undefined"
          @click="decide('confirm')"
        >
          {{ confirmLabel }}
        </BaseButton>
        <BaseButton
          write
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
      <QuoteProposal v-if="action?.quote" :quote="action.quote" folded />
    </template>
  </section>
</template>
