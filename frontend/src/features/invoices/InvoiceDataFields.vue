<script setup lang="ts">
// Datos del borrador de factura (docs/08 §8.2): cliente, descripción, para quién es la obra y, en
// «Más opciones», retención, inversión, garantía, vencimiento y fecha de operación. El IVA es un
// resultado (CA-FA-16); la inversión solo se ofrece con una empresa y la garantía solo en la
// completa y en la final (CA-FA-17); la retención va vacía y ofrece la última sin aplicarla
// (CA-FA-18). Lo que viene del presupuesto no se edita aquí.
import { computed, onMounted, ref, useId } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import { getProfessional } from "@/features/profile/api";
import { formatQuantity } from "@/lib/format";
import { addMonths, spainToday } from "@/lib/spainDate";
import { useQuotesStore } from "@/stores/quotes";
import type { InvoiceDraft } from "./useInvoiceDraft";

const RECIPIENTS = ["private", "community", "rented_dwelling", "business"] as const;
const GUARANTEE_MONTHS = [6, 12, 24] as const;

const props = defineProps<{ draft: InvoiceDraft }>();
const open = defineModel<boolean>("open", { required: true });
const optionsOpen = defineModel<boolean>("optionsOpen", { required: true });
const emit = defineEmits<{ editCustomer: []; changeCustomer: [] }>();

const { t } = useI18n();
const store = useQuotesStore();
const uid = useId();
const form = props.draft.form;
const frozen = props.draft.readonly;
const inv = computed(() => props.draft.invoice.value);

const isBusiness = computed(() => form.recipientType === "business");
const showDwelling = computed(() => form.recipientType !== null && !isBusiness.value);
const allowsGuarantee = computed(() => inv.value.phase === "full" || inv.value.phase === "final");
const customerIncomplete = computed(() =>
  inv.value.missing.some((m) => m === "recipient_tax_id" || m === "recipient_address"),
);
const lastWithholding = computed(() => {
  const pct = inv.value.last_withholding_pct;
  return pct && isBusiness.value && !form.withholding.trim() ? formatQuantity(pct) : null;
});
const paymentDays = ref<number | null>(null);

function useLastWithholding() {
  const pct = inv.value.last_withholding_pct;
  if (!pct) return;
  form.withholding = formatQuantity(pct);
  props.draft.commit();
}

/** La garantía hasta dentro de unos meses, contados desde hoy en España (R8-F-14). */
function guaranteeIn(months: number) {
  form.guaranteeDate = addMonths(spainToday(), months);
  props.draft.commit();
}

function clearGuarantee() {
  form.guaranteeRate = "";
  form.guaranteeDate = "";
  props.draft.commit();
}

onMounted(async () => {
  const r = await getProfessional();
  if (r.ok) paymentDays.value = r.data.payment_days;
});
</script>

<template>
  <BaseDisclosure v-model="open" :label="t('invoices.editor.data')">
    <div class="flex flex-col gap-4" data-testid="invoice-data">
      <div class="flex flex-col gap-1">
        <span class="text-sm font-medium text-text">{{ t("invoices.editor.customer") }}</span>
        <p class="break-words text-text" data-testid="customer-name">
          {{ inv.customer.name }}
        </p>
        <p v-if="customerIncomplete" class="text-sm font-semibold text-warning">
          <span aria-hidden="true">(!)</span> {{ t("invoices.editor.customerMissing") }}
        </p>
        <p v-if="inv.quote" class="text-sm text-muted">
          {{ t("invoices.editor.customerFromQuote", { number: inv.quote.number }) }}
        </p>
        <div v-if="!frozen && !store.readOnly" class="flex flex-wrap gap-2">
          <BaseButton variant="secondary" @click="emit('editCustomer')">
            {{ t("customerSheet.edit") }}
          </BaseButton>
          <BaseButton v-if="!inv.quote" variant="ghost" @click="emit('changeCustomer')">
            {{ t("invoices.editor.customerChange") }}
          </BaseButton>
        </div>
      </div>

      <div class="flex flex-col gap-1" data-field="description">
        <label :for="`${uid}-desc`" class="text-sm font-medium text-text">
          {{ t("invoices.editor.description") }}
        </label>
        <textarea
          :id="`${uid}-desc`"
          v-model="form.description"
          rows="3"
          maxlength="500"
          :readonly="frozen"
          :aria-describedby="`${uid}-desc-help`"
          class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text read-only:bg-surface-alt"
          @focusout="draft.commit()"
        />
        <p :id="`${uid}-desc-help`" class="text-sm text-muted">
          {{ t("invoices.editor.descriptionHelp") }}
        </p>
      </div>

      <div v-if="inv.quote" class="flex flex-col gap-1" data-testid="recipient-from-quote">
        <span class="text-sm font-medium text-text">
          {{ t("invoices.editor.recipient.legend") }}
        </span>
        <p class="text-text">
          {{
            form.recipientType
              ? t(`invoices.editor.recipient.${form.recipientType}`)
              : t("quotes.detail.recipient.pending")
          }}
          <template v-if="showDwelling && form.dwelling !== null">
            · {{ t("invoices.editor.dwelling.legend") }}:
            {{
              form.dwelling ? t("invoices.editor.dwelling.yes") : t("invoices.editor.dwelling.no")
            }}
          </template>
        </p>
        <RouterLink
          :to="{ name: 'quote', params: { id: inv.quote.id } }"
          class="focus-ring inline-flex min-h-11 items-center self-start font-semibold"
        >
          {{ t("invoices.editor.recipient.fromQuote", { number: inv.quote.number }) }}
        </RouterLink>
      </div>
      <template v-else>
        <fieldset class="flex flex-col gap-1" data-field="recipient_type" :disabled="frozen">
          <legend class="text-sm font-medium text-text">
            {{ t("invoices.editor.recipient.legend") }}
          </legend>
          <label
            v-for="r in RECIPIENTS"
            :key="r"
            class="flex min-h-11 cursor-pointer items-start gap-3 py-2 text-text"
          >
            <input
              v-model="form.recipientType"
              type="radio"
              :name="`${uid}-recipient`"
              :value="r"
              class="focus-ring mt-1 h-5 w-5 shrink-0"
              :aria-describedby="r === 'rented_dwelling' ? `${uid}-rented-help` : undefined"
              @change="draft.commit()"
            />
            <span class="flex flex-col">
              {{ t(`invoices.editor.recipient.${r}`) }}
              <span
                v-if="r === 'rented_dwelling'"
                :id="`${uid}-rented-help`"
                class="text-sm text-muted"
              >
                {{ t("invoices.editor.recipient.rented_dwellingHelp") }}
              </span>
            </span>
          </label>
        </fieldset>
        <fieldset
          v-if="showDwelling"
          class="flex flex-col gap-1"
          data-field="dwelling_over_two_years"
          :disabled="frozen"
        >
          <legend class="text-sm font-medium text-text">
            {{ t("invoices.editor.dwelling.legend") }}
          </legend>
          <div class="flex gap-4">
            <label
              v-for="v in [true, false]"
              :key="String(v)"
              class="flex min-h-11 cursor-pointer items-center gap-2 text-text"
            >
              <input
                v-model="form.dwelling"
                type="radio"
                :name="`${uid}-dwelling`"
                :value="v"
                class="focus-ring h-5 w-5"
                @change="draft.commit()"
              />
              {{ v ? t("invoices.editor.dwelling.yes") : t("invoices.editor.dwelling.no") }}
            </label>
          </div>
        </fieldset>
      </template>

      <BaseDisclosure v-model="optionsOpen" :label="t('invoices.editor.moreOptions')">
        <div class="flex flex-col gap-4" data-testid="invoice-options">
          <div class="flex flex-col gap-2">
            <BaseField
              v-model="form.withholding"
              data-field="withholding"
              :label="t('invoices.editor.withholding.label')"
              inputmode="decimal"
              autocomplete="off"
              :hint="t('invoices.editor.withholding.help')"
              :error="draft.scalarError('withholding')"
              :readonly="frozen"
              @focusout="
                draft.touch('withholding');
                draft.commit();
              "
            />
            <div
              v-if="lastWithholding && !frozen"
              class="flex flex-wrap items-center gap-2"
              data-testid="last-withholding"
            >
              <p class="text-sm text-text">
                {{ t("invoices.editor.withholding.last", { pct: lastWithholding }) }}
              </p>
              <BaseButton variant="secondary" @click="useLastWithholding">
                {{ t("invoices.editor.withholding.use", { pct: lastWithholding }) }}
              </BaseButton>
            </div>
          </div>

          <div v-if="isBusiness" class="flex flex-col gap-1" data-testid="reverse-charge">
            <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
              <input
                v-model="form.reverseCharge"
                type="checkbox"
                class="focus-ring h-5 w-5 shrink-0"
                :disabled="frozen"
                :aria-describedby="`${uid}-isp-help`"
                @change="draft.commit()"
              />
              {{ t("invoices.editor.reverseCharge.label") }}
            </label>
            <p :id="`${uid}-isp-help`" class="text-sm text-muted">
              {{ t("invoices.editor.reverseCharge.help") }}
            </p>
          </div>

          <fieldset
            v-if="allowsGuarantee"
            class="flex flex-col gap-2"
            data-field="guarantee"
            data-testid="guarantee"
            :disabled="frozen"
          >
            <legend class="text-sm font-medium text-text">
              {{ t("invoices.editor.guarantee.legend") }}
            </legend>
            <p class="text-sm text-muted">{{ t("invoices.editor.guarantee.help") }}</p>
            <div class="grid grid-cols-2 gap-3">
              <BaseField
                v-model="form.guaranteeRate"
                :label="t('invoices.editor.guarantee.rate')"
                inputmode="decimal"
                autocomplete="off"
                @focusout="
                  draft.touch('guarantee');
                  draft.commit();
                "
              />
              <BaseField
                v-model="form.guaranteeDate"
                type="date"
                :label="t('invoices.editor.guarantee.until')"
                autocomplete="off"
                @focusout="
                  draft.touch('guarantee');
                  draft.commit();
                "
              />
            </div>
            <div class="flex flex-wrap gap-2">
              <BaseButton
                v-for="m in GUARANTEE_MONTHS"
                :key="m"
                variant="secondary"
                @click="guaranteeIn(m)"
              >
                {{ t("invoices.editor.guarantee.months", { n: m }) }}
              </BaseButton>
              <BaseButton
                v-if="form.guaranteeRate || form.guaranteeDate"
                variant="ghost"
                @click="clearGuarantee"
              >
                {{ t("invoices.editor.guarantee.clear") }}
              </BaseButton>
            </div>
            <p v-if="draft.scalarError('guarantee')" class="text-sm text-danger">
              {{ draft.scalarError("guarantee") }}
            </p>
          </fieldset>

          <fieldset class="flex flex-col gap-1" :disabled="frozen" data-field="due_date">
            <legend class="text-sm font-medium text-text">
              {{ t("invoices.editor.due.legend") }}
            </legend>
            <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
              <input
                v-model="form.dueManual"
                type="radio"
                :name="`${uid}-due`"
                :value="false"
                class="focus-ring h-5 w-5"
                @change="draft.commit()"
              />
              {{
                paymentDays === 0
                  ? t("invoices.editor.due.cash")
                  : t("invoices.editor.due.auto", { days: paymentDays ?? 30 })
              }}
            </label>
            <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
              <input
                v-model="form.dueManual"
                type="radio"
                :name="`${uid}-due`"
                :value="true"
                class="focus-ring h-5 w-5"
                @change="draft.commit()"
              />
              {{ t("invoices.editor.due.manual") }}
            </label>
            <BaseField
              v-if="form.dueManual"
              v-model="form.dueDate"
              data-field="dueDate"
              type="date"
              :label="t('invoices.editor.due.date')"
              :error="draft.scalarError('dueDate')"
              @focusout="
                draft.touch('dueDate');
                draft.commit();
              "
            />
          </fieldset>

          <BaseField
            v-model="form.operationDate"
            data-field="operationDate"
            type="date"
            :label="t('invoices.editor.operationDate.label')"
            :hint="t('invoices.editor.operationDate.help')"
            :error="draft.scalarError('operationDate')"
            :readonly="frozen"
            @focusout="
              draft.touch('operationDate');
              draft.commit();
            "
          />
        </div>
      </BaseDisclosure>
    </div>
  </BaseDisclosure>
</template>
