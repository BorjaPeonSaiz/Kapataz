<script setup lang="ts">
// Campos de la extracción en el orden de docs/05 §5.2. Lo que el documento no trae queda vacío
// y editable; nada se rellena por inferencia ni se recalcula aquí.
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import type { DocumentKind } from "./api";
import { emptyLine, SUBJECT_MAX_LENGTH, type ExtractionForm } from "./form";
import { isSupplierKind } from "./kinds";
import ReviewField from "./ReviewField.vue";

const props = defineProps<{
  kind: DocumentKind;
  readonly: boolean;
  /** Aún no se ha elegido si es propio o de un proveedor. */
  uncertain?: boolean;
}>();
const form = defineModel<ExtractionForm>({ required: true });
const emit = defineEmits<{ removed: [] }>();

const { t } = useI18n();
// En una compra, quien emite es el proveedor, y a quien va dirigida, el profesional. Mientras no se
// sepa de quién es, los nombres son neutros (RN-14).
const purchase = computed(() => isSupplierKind(props.kind));

function addLine() {
  form.value.lines.push(emptyLine());
}
function removeLine(i: number) {
  form.value.lines.splice(i, 1);
  emit("removed");
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <section class="grid gap-3 sm:grid-cols-2">
      <ReviewField v-model="form.number" path="number" :label="t('documents.field.number')" />
      <ReviewField
        v-model="form.issue_date"
        path="issue_date"
        type="date"
        :label="t('documents.field.issueDate')"
      />
      <ReviewField
        v-if="kind === 'presupuesto' || kind === 'oferta_proveedor'"
        v-model="form.valid_until"
        path="valid_until"
        type="date"
        :label="t('documents.field.validUntil')"
      />
      <ReviewField
        v-else-if="kind !== 'albaran_proveedor'"
        v-model="form.due_date"
        path="due_date"
        type="date"
        :label="t('documents.field.dueDate')"
      />
      <ReviewField
        v-model="form.subject"
        path="subject"
        :maxlength="SUBJECT_MAX_LENGTH"
        :label="t('documents.field.subject')"
        :help="t('documents.field.subjectHelp')"
      />
    </section>

    <fieldset class="flex flex-col gap-3">
      <legend class="mb-2 font-display text-lg text-text">
        {{ purchase && !uncertain ? t("documents.field.supplier") : t("documents.field.issuer") }}
      </legend>
      <slot v-if="purchase" name="party" />
      <ReviewField
        v-model="form.issuer.name"
        path="issuer.name"
        :label="t('documents.field.name')"
      />
      <ReviewField
        v-model="form.issuer.tax_id"
        path="issuer.tax_id"
        :label="t('documents.field.taxId')"
      />
      <ReviewField
        v-model="form.issuer.address"
        path="issuer.address"
        :label="t('documents.field.address')"
      />
    </fieldset>

    <fieldset class="flex flex-col gap-3">
      <legend class="mb-2 font-display text-lg text-text">
        {{ purchase || uncertain ? t("documents.field.recipient") : t("documents.field.customer") }}
      </legend>
      <slot v-if="!purchase" name="party" />
      <ReviewField
        v-model="form.customer.name"
        path="customer.name"
        :label="t('documents.field.name')"
      />
      <ReviewField
        v-model="form.customer.tax_id"
        path="customer.tax_id"
        :label="t('documents.field.taxId')"
      />
      <ReviewField
        v-model="form.customer.address"
        path="customer.address"
        :label="t('documents.field.address')"
      />
    </fieldset>

    <section class="flex flex-col gap-3" aria-labelledby="lines-title">
      <h3 id="lines-title" class="font-display text-lg text-text">
        {{ t("documents.field.lines") }}
      </h3>
      <ul class="flex flex-col gap-3">
        <li
          v-for="(line, i) in form.lines"
          :key="i"
          class="flex flex-col gap-3 rounded-md border border-border bg-surface p-3"
        >
          <p class="text-sm text-muted">{{ t("documents.field.line", { n: i + 1 }) }}</p>
          <ReviewField
            v-model="line.concept"
            :path="`lines[${i}].concept`"
            :label="t('documents.field.concept')"
          />
          <ReviewField
            v-if="purchase"
            v-model="line.item_reference"
            :path="`lines[${i}].item_reference`"
            :label="t('documents.field.itemReference')"
          />
          <div class="grid grid-cols-2 gap-3">
            <ReviewField
              v-model="line.quantity"
              :path="`lines[${i}].quantity`"
              inputmode="decimal"
              :label="t('documents.field.quantity')"
            />
            <ReviewField
              v-model="line.unit"
              :path="`lines[${i}].unit`"
              :label="t('documents.field.unit')"
            />
            <ReviewField
              v-model="line.unit_price"
              :path="`lines[${i}].unit_price`"
              inputmode="decimal"
              :label="`${t('documents.field.unitPrice')} (€)`"
            />
            <ReviewField
              v-model="line.discount"
              :path="`lines[${i}].discount`"
              inputmode="decimal"
              :label="`${t('documents.field.discount')} (%)`"
            />
            <ReviewField
              v-model="line.amount"
              :path="`lines[${i}].amount`"
              inputmode="decimal"
              :label="`${t('documents.field.amount')} (€)`"
            />
            <ReviewField
              v-model="line.vat_rate"
              :path="`lines[${i}].vat_rate`"
              inputmode="decimal"
              :label="`${t('documents.field.vatRate')} (%)`"
            />
          </div>
          <BaseButton v-if="!readonly" variant="ghost" @click="removeLine(i)">
            {{ t("documents.field.removeLine", { n: i + 1 }) }}
          </BaseButton>
        </li>
      </ul>
      <BaseButton v-if="!readonly" variant="secondary" @click="addLine">
        {{ t("documents.field.addLine") }}
      </BaseButton>
    </section>

    <section class="flex flex-col gap-3" aria-labelledby="vat-title">
      <h3 id="vat-title" class="font-display text-lg text-text">{{ t("documents.field.vat") }}</h3>
      <div
        v-for="(row, i) in form.vat_breakdown"
        :key="i"
        class="grid grid-cols-3 gap-3 rounded-md border border-border bg-surface p-3"
      >
        <ReviewField
          v-model="row.rate"
          :path="`vat_breakdown[${i}].rate`"
          inputmode="decimal"
          :label="`${t('documents.field.vatRate')} (%)`"
        />
        <ReviewField
          v-model="row.base"
          :path="`vat_breakdown[${i}].base`"
          inputmode="decimal"
          :label="`${t('documents.field.base')} (€)`"
        />
        <ReviewField
          v-model="row.amount"
          :path="`vat_breakdown[${i}].amount`"
          inputmode="decimal"
          :label="`${t('documents.field.amount')} (€)`"
        />
      </div>
      <label class="flex min-h-[44px] items-center gap-2 text-text">
        <input v-model="form.reverse_charge" type="checkbox" :disabled="readonly" class="h-5 w-5" />
        {{ t("documents.field.reverseCharge") }}
      </label>
    </section>

    <section class="grid gap-3 sm:grid-cols-2">
      <ReviewField
        v-model="form.withholding_rate"
        path="withholding_rate"
        inputmode="decimal"
        :label="t('documents.field.withholdingRate')"
      />
      <ReviewField
        v-model="form.withholding_amount"
        path="withholding_amount"
        inputmode="decimal"
        :label="`${t('documents.field.withholdingAmount')} (€)`"
      />
      <ReviewField
        v-model="form.guarantee_rate"
        path="guarantee_rate"
        inputmode="decimal"
        :label="t('documents.field.guaranteeRate')"
      />
      <ReviewField
        v-model="form.guarantee_amount"
        path="guarantee_amount"
        inputmode="decimal"
        :label="`${t('documents.field.guaranteeAmount')} (€)`"
      />
      <ReviewField
        v-model="form.total"
        path="total"
        inputmode="decimal"
        :label="`${t('documents.field.total')} (€)`"
      />
      <ReviewField
        v-model="form.amount_due"
        path="amount_due"
        inputmode="decimal"
        :label="`${t(purchase ? 'documents.field.amountToPay' : 'documents.field.amountDue')} (€)`"
      />
    </section>
  </div>
</template>
