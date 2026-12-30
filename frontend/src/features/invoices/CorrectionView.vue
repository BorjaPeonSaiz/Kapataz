<script setup lang="ts">
// Corregir una factura emitida (/facturas/:id/corregir, docs/08 §10.2, D9). Paso 1: qué ha pasado,
// en lenguaje llano; la clase (R1, R4) y el tipo solo salen en «Detalles para la gestoría»
// (CA-FA-39). Paso 2: cómo tenía que ser; el usuario escribe el valor correcto y la línea de
// diferencia la pone el servidor (CA-FA-40, E4). Un impago no prepara nada, y subir el IVA a un
// particular tampoco: los dos remiten a la gestoría (CA-FA-41). Si ya hay un borrador de
// rectificativa entre las facturas que comparten saldo, se abre ese.
import { computed, nextTick, reactive, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDisclosure from "@/components/base/BaseDisclosure.vue";
import BaseField from "@/components/base/BaseField.vue";
import LinkButton from "@/components/base/LinkButton.vue";
import { getCustomer } from "@/features/customers/api";
import CustomerSheet from "@/features/customers/CustomerSheet.vue";
import { isBlank, MONEY, parseDecimal, PERCENT, QUANTITY, toInput } from "@/lib/decimal";
import { formatMoney } from "@/lib/format";
import { useTypedWork } from "@/lib/unsavedWork";
import { useQuotesStore } from "@/stores/quotes";
import {
  createCorrection,
  getCorrectionOptions,
  getInvoice,
  type CorrectableLine,
  type CorrectionBody,
  type CorrectionCause,
  type CorrectionOptions,
  type Invoice,
  type InvoiceRecipient,
} from "./api";
import InvoiceStateAlerts from "./InvoiceStateAlerts.vue";
import SignedAmount from "@/components/base/SignedAmount.vue";
import type { LoadState } from "./useLoadInvoice";

type Cause = CorrectionCause["cause"];
/** El impago no es una corrección: no lo da el servidor y no prepara nada. */
type Choice = Cause | "unpaid";
type AmountLine = {
  position: number;
  quantity: string;
  unitPrice: string;
  discount: string;
  notDone: boolean;
};
type VatLine = { position: number; isMaterial: boolean; outsideWorks: boolean };

const RECIPIENTS = ["private", "community", "rented_dwelling", "business"] as const;

const { t } = useI18n();
useTypedWork();
const route = useRoute();
const router = useRouter();
const store = useQuotesStore();
const uid = useId();

const id = computed(() => String(route.params.id));
const state = ref<LoadState>("loading");
const invoice = ref<Invoice | null>(null);
const options = ref<CorrectionOptions | null>(null);
/** No se puede corregir esta factura: por qué, y a cuál ir. */
const blocked = ref<{ text: string; to?: string; label?: string } | null>(null);
const choice = ref<Choice | null>(null);
const busy = ref(false);
const attempted = ref(false);
const failure = ref("");
const failureEl = ref<HTMLElement | null>(null);
const customerSheet = ref(false);

const description = ref("");
const texts = reactive<Record<number, string>>({});
const gross = ref("");
const amounts = ref<AmountLine[]>([]);
const vat = reactive<{
  recipient: InvoiceRecipient | null;
  dwelling: boolean | null;
  reverseCharge: boolean;
  lines: VatLine[];
}>({ recipient: null, dwelling: null, reverseCharge: false, lines: [] });

async function load() {
  state.value = "loading";
  blocked.value = null;
  const [inv, opts] = await Promise.all([getInvoice(id.value), getCorrectionOptions(id.value)]);
  if (!inv.ok) {
    store.observe(inv);
    state.value = inv.offline ? "offline" : inv.status === 404 ? "notFound" : "error";
    return;
  }
  invoice.value = inv.data;
  if (!opts.ok) {
    store.observe(opts);
    if (opts.type === PROBLEM.invoiceNotIssued) {
      await router.replace({ name: "invoice", params: { id: id.value } });
      return;
    }
    if (opts.type === PROBLEM.invoiceSubstituted && opts.substitutedBy) {
      blocked.value = {
        text: t("invoices.correct.substituted"),
        to: opts.substitutedBy,
        label: t("invoices.correct.openSubstitute"),
      };
    } else if (opts.reason === "difference_corrective") {
      const original = inv.data.correction?.rectified[0];
      blocked.value = {
        text: t("invoices.correct.reason.difference_corrective"),
        to: original?.invoice_id,
        label: original ? t("invoices.correct.openOriginal", { number: original.number }) : "",
      };
    } else {
      state.value = opts.offline ? "offline" : "error";
      return;
    }
    state.value = "ready";
    return;
  }
  if (opts.data.draft_id) {
    await router.replace({ name: "invoice", params: { id: opts.data.draft_id } });
    return;
  }
  options.value = opts.data;
  reset(inv.data, opts.data);
  state.value = "ready";
}
watch(id, () => void load(), { immediate: true });

function reset(inv: Invoice, opts: CorrectionOptions) {
  description.value = inv.description ?? "";
  for (const l of opts.lines) texts[l.position] = l.description;
  gross.value = toInput(opts.gross_amount, 2);
  amounts.value = opts.lines.map((l) => ({
    position: l.position,
    quantity: toInput(l.quantity),
    unitPrice: toInput(l.unit_price, 2),
    discount: toInput(l.discount_pct),
    notDone: false,
  }));
  vat.recipient = inv.recipient_type;
  vat.dwelling = inv.dwelling_over_two_years;
  vat.reverseCharge = inv.reverse_charge;
  vat.lines = opts.lines.map((l) => ({
    position: l.position,
    isMaterial: l.is_material,
    outsideWorks: l.outside_works,
  }));
}

const inv = computed(() => invoice.value);
const causes = computed(() => options.value?.causes ?? []);
const selected = computed(() => causes.value.find((c) => c.cause === choice.value) ?? null);
const lines = computed(() => options.value?.lines ?? []);
const isAdvance = computed(() => (options.value?.gross_amount ?? null) !== null);
const lineOf = (position: number) => lines.value.find((l) => l.position === position);
const showDwelling = computed(() => vat.recipient !== null && vat.recipient !== "business");

// --- Validar y armar lo que se manda --------------------------------------------------------

const negative = (text: string) => text.trim().startsWith("-");
const same = (a: string | null, b: string | null) =>
  (a === null || a === "" ? null : Number(a)) === (b === null || b === "" ? null : Number(b));

function amountErrors(l: AmountLine): { quantity?: string; unitPrice?: string; discount?: string } {
  if (!attempted.value || l.notDone) return {};
  const out: { quantity?: string; unitPrice?: string; discount?: string } = {};
  const q = parseDecimal(l.quantity, QUANTITY);
  if (negative(l.quantity) || q === null || !(Number(q) > 0)) {
    out.quantity = t("invoices.correct.amount.quantityError");
  }
  if (negative(l.unitPrice) || parseDecimal(l.unitPrice, MONEY) === null) {
    out.unitPrice = t("invoices.editor.lines.priceError");
  }
  if (!isBlank(l.discount)) {
    const d = parseDecimal(l.discount, PERCENT);
    if (negative(l.discount) || d === null || Number(d) > 100) {
      out.discount = t("quotes.lines.error.discount");
    }
  }
  return out;
}

const grossError = computed(() => {
  if (!attempted.value) return "";
  const g = parseDecimal(gross.value, MONEY);
  return negative(gross.value) || g === null ? t("invoices.correct.amount.grossError") : "";
});

function changedAmounts(original: CorrectableLine[]) {
  return amounts.value.filter((l) => {
    const o = original.find((x) => x.position === l.position);
    if (!o) return false;
    if (l.notDone) return true;
    return (
      !same(parseDecimal(l.quantity, QUANTITY), o.quantity) ||
      !same(parseDecimal(l.unitPrice, MONEY), o.unit_price) ||
      !same(isBlank(l.discount) ? null : parseDecimal(l.discount, PERCENT), o.discount_pct)
    );
  });
}

/** El cuerpo de la corrección, o el texto de por qué todavía no se puede mandar. */
function build(): CorrectionBody | string {
  const opts = options.value;
  const c = choice.value;
  if (!opts || !c || c === "unpaid") return t("invoices.correct.pick");
  switch (c) {
    case "not_due":
      return { cause: "not_due" };
    case "wrong_data": {
      const changedTexts = opts.lines
        .filter((l) => (texts[l.position] ?? "").trim() !== l.description)
        .map((l) => ({ position: l.position, description: (texts[l.position] ?? "").trim() }));
      if (changedTexts.some((l) => !l.description)) return t("invoices.correct.data.emptyLine");
      // Sin cambios aquí puede bastar con el cliente: lo mira `prepare` (R8-F-03).
      const desc = description.value.trim();
      return { cause: "wrong_data", description: desc || null, lines: changedTexts };
    }
    case "wrong_amount":
    case "work_changed": {
      if (isAdvance.value) {
        if (grossError.value) return grossError.value;
        const g = parseDecimal(gross.value, MONEY)!;
        if (same(g, opts.gross_amount)) return t("invoices.correct.amount.nothing");
        return { cause: c, gross_amount: g };
      }
      if (amounts.value.some((l) => Object.keys(amountErrors(l)).length)) {
        return t("invoices.correct.amount.invalid");
      }
      const changed = changedAmounts(opts.lines);
      if (!changed.length) return t("invoices.correct.amount.nothing");
      return {
        cause: c,
        lines: changed.map((l) => ({
          position: l.position,
          quantity: l.notDone ? null : parseDecimal(l.quantity, QUANTITY),
          unit_price: parseDecimal(l.unitPrice, MONEY) ?? lineOf(l.position)!.unit_price,
          discount_pct: isBlank(l.discount) ? null : parseDecimal(l.discount, PERCENT),
        })),
      };
    }
    case "wrong_vat": {
      if (!vat.recipient) return t("invoices.correct.vat.recipientMissing");
      if (showDwelling.value && vat.dwelling === null) {
        return t("invoices.correct.vat.dwellingMissing");
      }
      const business = vat.recipient === "business";
      return {
        cause: "wrong_vat",
        recipient_type: vat.recipient,
        dwelling_over_two_years: business ? null : vat.dwelling,
        reverse_charge: business && vat.reverseCharge,
        lines: vat.lines
          .filter((l) => {
            const o = lineOf(l.position);
            return o && (o.is_material !== l.isMaterial || o.outside_works !== l.outsideWorks);
          })
          .map((l) => ({
            position: l.position,
            is_material: l.isMaterial,
            outside_works: l.outsideWorks,
          })),
      };
    }
  }
}

/** Lo que se manda no cambia nada de lo escrito en la factura. */
function onlyCustomer(body: CorrectionBody): boolean {
  return (
    body.cause === "wrong_data" &&
    !body.lines?.length &&
    (body.description ?? "") === (inv.value?.description ?? "")
  );
}

/**
 * Los datos del cliente ya no son los de la factura: corregidos aquí o en su ficha. La factura
 * nueva los copia al emitirla. Si no se pueden leer, decide el servidor.
 */
async function customerChanged(): Promise<boolean> {
  const shown = inv.value?.recipient;
  if (!inv.value || !shown) return true;
  const r = store.observe(await getCustomer(inv.value.customer.id));
  if (!r.ok) return true;
  const now = r.data;
  return (
    now.name !== shown.name ||
    (now.tax_id ?? "") !== shown.tax_id ||
    (now.address ?? "") !== shown.address
  );
}

async function showFailure(text: string) {
  failure.value = text;
  await nextTick();
  failureEl.value?.focus();
}

async function prepare() {
  if (busy.value) return;
  attempted.value = true;
  failure.value = "";
  const body = build();
  if (typeof body === "string") {
    await showFailure(body);
    return;
  }
  busy.value = true;
  if (onlyCustomer(body) && !(await customerChanged())) {
    busy.value = false;
    await showFailure(t("invoices.correct.data.nothing"));
    return;
  }
  const r = await createCorrection(id.value, body);
  busy.value = false;
  if (r.ok) {
    await router.push({ name: "invoice", params: { id: r.data.id } });
    return;
  }
  store.observe(r);
  if (r.type === PROBLEM.correctionUnavailable && r.reason === "draft_exists") {
    await load();
    return;
  }
  if (r.type === PROBLEM.correctionUnavailable && r.reason) {
    await showFailure(
      t(`invoices.correct.reason.${r.reason}`, { amount: formatMoney(r.extraVat ?? null) }),
    );
    return;
  }
  await showFailure(r.offline ? t("errors.network") : t(problemMessageKey(r)));
}

function pick() {
  attempted.value = false;
  failure.value = "";
}

async function onCustomerSaved() {
  customerSheet.value = false;
}
</script>

<template>
  <InvoiceStateAlerts
    v-if="state !== 'ready' || !inv"
    :state="state === 'ready' ? 'loading' : state"
    :title="t('invoices.stateTitle.correct')"
    @retry="load"
  />
  <main v-else id="contenido" class="mx-auto flex max-w-column flex-col gap-4 p-4 pb-32 lg:pb-6">
    <header class="flex flex-col gap-2">
      <RouterLink
        :to="{ name: 'invoice', params: { id: inv.id } }"
        class="focus-ring inline-flex min-h-11 items-center self-start rounded-full px-3 font-semibold"
      >
        ‹ {{ inv.number }}
      </RouterLink>
      <h1 class="font-display text-2xl text-text">
        {{ t("invoices.correct.title", { number: inv.number }) }}
      </h1>
      <p class="text-text">{{ t("invoices.correct.intro") }}</p>
    </header>

    <BaseAlert v-if="blocked" tone="info" :title="blocked.text">
      <template v-if="blocked.to" #actions>
        <LinkButton variant="secondary" :to="{ name: 'invoice', params: { id: blocked.to } }">
          {{ blocked.label }}
        </LinkButton>
      </template>
    </BaseAlert>

    <template v-else-if="options">
      <fieldset class="flex flex-col gap-1" data-testid="causes">
        <legend class="font-display text-xl text-text">{{ t("invoices.correct.what") }}</legend>
        <div v-for="c in causes" :key="c.cause" class="flex flex-col py-1">
          <label
            class="flex min-h-11 items-start gap-3 text-text"
            :class="c.available ? 'cursor-pointer' : 'text-muted'"
          >
            <input
              v-model="choice"
              type="radio"
              :name="`${uid}-cause`"
              :value="c.cause"
              :disabled="!c.available || store.readOnly"
              :aria-describedby="c.reason ? `${uid}-${c.cause}-why` : undefined"
              :data-cause="c.cause"
              class="focus-ring mt-1 h-5 w-5 shrink-0"
              @change="pick"
            />
            <span class="flex flex-col">
              <span>{{ t(`invoices.correct.cause.${c.cause}`) }}</span>
              <span v-if="c.reason" :id="`${uid}-${c.cause}-why`" class="text-sm">
                {{
                  c.reason === "vat_increase"
                    ? t("invoices.correct.reason.vat_increaseShort")
                    : t(`invoices.correct.reason.${c.reason}`)
                }}
              </span>
            </span>
          </label>
        </div>
        <label class="flex min-h-11 cursor-pointer items-start gap-3 py-1 text-text">
          <input
            v-model="choice"
            type="radio"
            :name="`${uid}-cause`"
            value="unpaid"
            data-cause="unpaid"
            class="focus-ring mt-1 h-5 w-5 shrink-0"
            @change="pick"
          />
          {{ t("invoices.correct.cause.unpaid") }}
        </label>
      </fieldset>

      <BaseAlert
        v-if="choice === 'unpaid'"
        tone="info"
        :title="t('invoices.correct.unpaid')"
        data-testid="unpaid"
      />

      <BaseDisclosure v-if="selected" :label="t('invoices.correct.details')">
        <p class="text-text" data-testid="tax-details">
          {{
            t("invoices.correct.detailsText", {
              cls: selected.invoice_class,
              type: t(`invoices.correct.type.${selected.correction_type}`),
            })
          }}
        </p>
        <p class="text-sm text-muted">{{ t("invoices.correct.detailsHelp") }}</p>
      </BaseDisclosure>

      <section v-if="selected" class="flex flex-col gap-3" :aria-labelledby="`${uid}-how`">
        <h2 :id="`${uid}-how`" class="font-display text-xl text-text">
          {{ t(choice === "not_due" ? "invoices.correct.notDueTitle" : "invoices.correct.how") }}
        </h2>

        <template v-if="choice === 'wrong_data'">
          <p class="text-text">{{ t("invoices.correct.data.customerHelp") }}</p>
          <div>
            <BaseButton variant="secondary" @click="customerSheet = true">
              {{ t("invoices.correct.data.customer", { name: inv.customer.name }) }}
            </BaseButton>
          </div>
          <div class="flex flex-col gap-1">
            <label :for="`${uid}-desc`" class="text-sm font-medium text-text">
              {{ t("invoices.editor.description") }}
            </label>
            <textarea
              :id="`${uid}-desc`"
              v-model="description"
              rows="3"
              maxlength="500"
              class="focus-ring w-full rounded-md border-2 border-border-strong bg-surface p-3 font-sans text-base text-text"
            />
          </div>
          <BaseField
            v-for="l in lines"
            :key="l.position"
            v-model="texts[l.position]"
            :label="t('invoices.correct.data.line', { n: l.position })"
            autocomplete="off"
            :maxlength="200"
          />
        </template>

        <template v-else-if="choice === 'wrong_amount' || choice === 'work_changed'">
          <p class="text-text">{{ t("invoices.correct.amount.intro") }}</p>
          <BaseField
            v-if="isAdvance"
            v-model="gross"
            :label="t('invoices.correct.amount.gross')"
            :hint="t('invoices.billing.advance.help')"
            inputmode="decimal"
            autocomplete="off"
            :error="grossError"
            data-testid="correct-gross"
          />
          <ul v-else class="flex flex-col gap-2" data-testid="correct-lines">
            <li
              v-for="l in amounts"
              :key="l.position"
              class="flex flex-col gap-2 rounded-md border border-border-strong p-3"
            >
              <div class="flex items-start justify-between gap-3">
                <h3 class="min-w-0 break-words font-sans text-base font-semibold text-text">
                  {{ lineOf(l.position)?.description }}
                </h3>
                <p class="shrink-0 text-right text-sm text-text">
                  {{ t("invoices.correct.amount.invoiced") }}
                  <SignedAmount :value="lineOf(l.position)?.invoiced" />
                </p>
              </div>
              <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
                <input v-model="l.notDone" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
                {{ t("invoices.correct.amount.notDone") }}
              </label>
              <div v-if="!l.notDone" class="grid grid-cols-2 gap-3">
                <BaseField
                  v-model="l.quantity"
                  :label="`${t('quotes.lines.quantity')} (${lineOf(l.position)?.unit ?? ''})`"
                  inputmode="decimal"
                  autocomplete="off"
                  :error="amountErrors(l).quantity"
                />
                <BaseField
                  v-model="l.unitPrice"
                  :label="t('quotes.lines.price')"
                  inputmode="decimal"
                  autocomplete="off"
                  :error="amountErrors(l).unitPrice"
                />
                <BaseField
                  v-model="l.discount"
                  :label="`${t('quotes.lines.discount')} (%)`"
                  inputmode="decimal"
                  autocomplete="off"
                  :error="amountErrors(l).discount"
                />
              </div>
            </li>
          </ul>
          <p class="text-sm text-muted">{{ t("invoices.correct.amount.serverDiff") }}</p>
        </template>

        <template v-else-if="choice === 'wrong_vat'">
          <fieldset class="flex flex-col gap-1">
            <legend class="text-sm font-medium text-text">
              {{ t("invoices.editor.recipient.legend") }}
            </legend>
            <label
              v-for="r in RECIPIENTS"
              :key="r"
              class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
            >
              <input
                v-model="vat.recipient"
                type="radio"
                :name="`${uid}-recipient`"
                :value="r"
                class="focus-ring h-5 w-5 shrink-0"
              />
              {{ t(`invoices.editor.recipient.${r}`) }}
            </label>
          </fieldset>
          <fieldset v-if="showDwelling" class="flex flex-col gap-1">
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
                  v-model="vat.dwelling"
                  type="radio"
                  :name="`${uid}-dwelling`"
                  :value="v"
                  class="focus-ring h-5 w-5"
                />
                {{ v ? t("invoices.editor.dwelling.yes") : t("invoices.editor.dwelling.no") }}
              </label>
            </div>
          </fieldset>
          <label
            v-if="vat.recipient === 'business'"
            class="flex min-h-11 cursor-pointer items-center gap-3 text-text"
          >
            <input
              v-model="vat.reverseCharge"
              type="checkbox"
              class="focus-ring h-5 w-5 shrink-0"
            />
            {{ t("invoices.editor.reverseCharge.label") }}
          </label>
          <fieldset v-for="l in vat.lines" :key="l.position" class="flex flex-col gap-1">
            <legend class="break-words font-semibold text-text">
              {{ lineOf(l.position)?.description }}
            </legend>
            <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
              <input v-model="l.isMaterial" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
              {{ t("quotes.lines.material") }}
            </label>
            <label class="flex min-h-11 cursor-pointer items-center gap-3 text-text">
              <input v-model="l.outsideWorks" type="checkbox" class="focus-ring h-5 w-5 shrink-0" />
              {{ t("quotes.lines.outside") }}
            </label>
          </fieldset>
        </template>

        <p v-else-if="choice === 'not_due'" class="text-text">
          {{ t("invoices.correct.notDue") }}
        </p>

        <div v-if="failure" ref="failureEl" tabindex="-1" class="outline-none">
          <BaseAlert tone="danger" :title="failure" />
        </div>
        <div>
          <BaseButton
            write
            size="lg"
            :loading="busy"
            :disabled="store.readOnly"
            data-testid="prepare-correction"
            @click="prepare"
          >
            {{ t("invoices.correct.prepare") }}
          </BaseButton>
        </div>
      </section>
    </template>

    <CustomerSheet
      v-if="customerSheet"
      :customer-id="inv.customer.id"
      @saved="onCustomerSaved"
      @cancel="customerSheet = false"
    />
  </main>
</template>
