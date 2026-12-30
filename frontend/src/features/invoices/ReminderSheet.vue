<script setup lang="ts">
// Hoja «Reclamar el pago» (docs/08 §10.3, RF-FA-14, CA-FA-42). El texto lo prepara el servidor,
// sin IA, con lo vencido y no con todo lo pendiente. Se puede editar, pero no se guarda, y solo
// sale de la app si el usuario lo comparte o lo copia. Lleva datos personales: no va a los logs.
import { computed, onMounted, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { failedState } from "@/api/result";
import { PROBLEM } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import LoadState from "@/components/base/LoadState.vue";
import { canSharePdf } from "@/features/quotes/usePdfDelivery";
import { useQuotesStore } from "@/stores/quotes";
import { getClaim, getInvoicePdf, type Invoice } from "./api";

const props = defineProps<{ invoice: Invoice }>();
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const quotes = useQuotesStore();
const uid = useId();

const state = ref<"loading" | "ready" | "error" | "offline" | "notOverdue">("loading");
const text = ref("");
const hasIban = ref(true);
const attach = ref(true);
const busy = ref(false);
const notice = ref("");
const failure = ref("");

const canShare = typeof navigator.share === "function";
const canAttach = canSharePdf();
const ready = computed(() => state.value === "ready");

async function load() {
  state.value = "loading";
  const r = quotes.observe(await getClaim(props.invoice.id));
  if (!r.ok) {
    state.value = r.type === PROBLEM.invoiceNotOverdue ? "notOverdue" : failedState(r);
    return;
  }
  text.value = r.data.text;
  hasIban.value = r.data.has_iban;
  state.value = "ready";
}
onMounted(load);

async function share() {
  if (!ready.value || busy.value) return;
  busy.value = true;
  notice.value = "";
  failure.value = "";
  const data: { text: string; files?: File[] } = { text: text.value };
  if (canAttach && attach.value) {
    const pdf = quotes.observe(await getInvoicePdf(props.invoice.id));
    if (pdf.ok) {
      data.files = [
        new File([pdf.data], `${props.invoice.number}.pdf`, { type: "application/pdf" }),
      ];
    }
  }
  try {
    await navigator.share(data);
  } catch (error) {
    const cause = error instanceof Error || error instanceof DOMException ? error.name : "";
    if (cause !== "AbortError") failure.value = t("invoices.claim.shareFailed");
  } finally {
    busy.value = false;
  }
}

async function copy() {
  if (!ready.value) return;
  notice.value = "";
  failure.value = "";
  try {
    await navigator.clipboard.writeText(text.value);
    notice.value = t("invoices.claim.copied");
  } catch {
    failure.value = t("invoices.claim.copyFailed");
  }
}
</script>

<template>
  <ConfirmSheet
    :title="t('invoices.claim.title')"
    :confirm-label="canShare ? t('invoices.claim.share') : t('invoices.claim.copy')"
    :extra-label="canShare && ready ? t('invoices.claim.copy') : undefined"
    :cancel-label="t('invoices.claim.cancel')"
    :confirm-disabled="!ready"
    :loading="busy"
    @confirm="canShare ? share() : copy()"
    @extra="copy"
    @cancel="emit('close')"
  >
    <div class="flex flex-col gap-3">
      <BaseAlert
        v-if="state === 'notOverdue'"
        tone="info"
        :title="t('invoices.claim.notOverdue')"
      />
      <LoadState
        v-else-if="state !== 'ready'"
        :state="state"
        :loading="t('invoices.claim.loading')"
        :error="t('invoices.claim.error')"
        @retry="load"
      />
      <template v-else>
        <p class="text-sm text-text">{{ t("invoices.claim.intro") }}</p>
        <p v-if="!hasIban" class="text-sm text-text" data-testid="no-iban">
          {{ t("invoices.claim.noIban") }}
        </p>
        <div class="flex flex-col gap-1">
          <label :for="`${uid}-text`" class="text-sm font-medium text-text">
            {{ t("invoices.claim.label") }}
          </label>
          <textarea
            :id="`${uid}-text`"
            v-model="text"
            rows="8"
            class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface px-4 py-2 font-sans text-base text-text"
          />
        </div>
        <label v-if="canShare && canAttach" class="flex min-h-11 items-center gap-3 text-text">
          <input v-model="attach" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
          {{ t("invoices.claim.attach") }}
        </label>
      </template>
      <p class="text-sm text-text" role="status" aria-live="polite">{{ notice }}</p>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
    </div>
  </ConfirmSheet>
</template>
