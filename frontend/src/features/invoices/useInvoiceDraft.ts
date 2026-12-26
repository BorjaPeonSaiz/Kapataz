// Edición del borrador de una factura (docs/08 §8.2). El guardado automático, los reintentos y las
// líneas son los de `useDocumentDraft`; aquí va lo propio de la factura.
//
// - 409 `factura-modificada`: pasa a solo lectura y deja de guardar. 409
//   `factura-emitida-inmutable`: ya se emitió en otro sitio.
import { computed, reactive, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM } from "@/api/problem";
import type { LineField } from "@/components/editor/lineForm";
import { useDocumentDraft, type SaveAttempt } from "@/components/editor/useDocumentDraft";
import { toInput } from "@/lib/decimal";
import { formatMoney } from "@/lib/format";
import { getInvoice, saveInvoiceDraft, type Invoice } from "./api";
import {
  draftBody,
  emptyLine,
  formErrors,
  formFromInvoice,
  isPriorLine,
  type InvoiceForm,
  type LineForm,
  type ScalarField,
} from "./invoiceForm";

export { AUTOSAVE_MS, RETRY_MS } from "@/components/editor/useDocumentDraft";
export type Conflict = "modified" | "issued";

export type InvoiceDraft = ReturnType<typeof useInvoiceDraft>;

export function useInvoiceDraft(initial: Invoice) {
  const { t } = useI18n();

  const invoice = shallowRef<Invoice>(initial);
  const form = reactive<InvoiceForm>(formFromInvoice(initial));
  const totals = computed(() => invoice.value.totals);
  const errors = computed(() => formErrors(form));

  const { shown, quietly, reread, reset, ...draft } = useDocumentDraft<LineForm, Invoice, Conflict>(
    {
      form,
      errors,
      emptyLine,
      attempt,
      conflictOf: (type) =>
        type === PROBLEM.invoiceModified
          ? "modified"
          : type === PROBLEM.invoiceIssuedImmutable
            ? "issued"
            : null,
      conflictTitle: () => t("invoices.editor.conflict.title"),
      total: () => totals.value.total ?? totals.value.base,
      totalText: (total) => t("invoices.totals.announce", { amount: formatMoney(total) }),
    },
  );

  function lineError(key: string, field: LineField): string {
    const code = errors.value.get(`line:${key}:${field}`);
    if (!code || !shown(`${key}:${field}`)) return "";
    return code === "price"
      ? t("invoices.editor.lines.priceError")
      : t(`quotes.lines.error.${code}`);
  }

  function scalarError(field: ScalarField): string {
    const code = errors.value.get(field);
    if (!code || !shown(field)) return "";
    if (field === "grossAmount") return t("invoices.editor.advance.error");
    if (field === "withholding") return t("invoices.editor.withholding.error");
    if (field === "guarantee") return t("invoices.editor.guarantee.error");
    return t("invoices.editor.dateError");
  }

  function attempt(): SaveAttempt<Invoice> {
    const { body, keys } = draftBody(invoice.value, form);
    return {
      send: () =>
        saveInvoiceDraft(invoice.value.id, { ...body, lock_version: invoice.value.lock_version }),
      saved: (next) => applyServer(next, keys),
    };
  }

  /** Vuelca lo que decide el servidor: importes de línea y su origen. */
  function applyServer(next: Invoice, keys: string[]) {
    invoice.value = next;
    quietly(() => {
      next.lines
        .filter((l) => !isPriorLine(l))
        .forEach((serverLine, i) => {
          const line = form.lines.find((l) => l.key === keys[i]);
          if (!line) return;
          line.amount = serverLine.amount;
          // En un anticipo, la cantidad y el precio de su línea salen de lo cobrado.
          if (form.advance) {
            line.quantity = toInput(serverLine.quantity);
            line.unitPrice = toInput(serverLine.unit_price, 2);
          }
          line.origin = serverLine.origin;
          line.quoteLineId = serverLine.quote_line_id;
        });
    });
  }

  /** «Cargar lo último»: vuelve a leer la factura. */
  async function reload(): Promise<Invoice | null> {
    const next = await reread(() => getInvoice(invoice.value.id));
    if (next?.status === "draft") apply(next);
    else if (next) draft.conflict.value = "issued";
    return next;
  }

  function apply(next: Invoice) {
    reset(() => {
      invoice.value = next;
      Object.assign(form, formFromInvoice(next));
    });
  }

  return { ...draft, invoice, totals, form, errors, lineError, scalarError, reload, apply };
}
