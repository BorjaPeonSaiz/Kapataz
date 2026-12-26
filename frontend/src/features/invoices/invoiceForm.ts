// Formulario del borrador de factura (docs/08 §8.2): pasa la factura del servidor a campos de
// texto, valida lo que se puede validar sin calcular nada y arma el cuerpo de `PUT /draft`. Los
// importes de línea y los totales nunca salen de aquí: los pone el servidor (RN-02, CA-FA-19).
import {
  emptyLineFields,
  isNegative,
  lineErrorEntries,
  lineFieldErrors,
  lineFieldsBody,
  lineFieldsFrom,
  nothingWritten,
  orNull,
  type LineErrorCode,
  type LineErrorKey,
  type LineFields,
} from "@/components/editor/lineForm";
import { decimalProblem, isBlank, MONEY, parseDecimal, PERCENT, toInput } from "@/lib/decimal";
import type {
  Invoice,
  InvoiceDraftBody,
  InvoiceLine,
  InvoiceLineBody,
  InvoiceRecipient,
} from "./api";

/** Las líneas de factura no tienen id en el servidor. */
export type LineForm = LineFields & {
  /** La línea del presupuesto de la que sale; sin ella, en una factura de un presupuesto, es
   *  trabajo adicional (lo decide el servidor). */
  quoteLineId: string | null;
  /** Lo pone el servidor; la persona no lo edita. */
  origin: InvoiceLine["origin"];
};

export type InvoiceForm = {
  /** Solo cambia en una factura suelta: la de un presupuesto lleva el cliente del presupuesto. */
  customerId: string;
  description: string;
  recipientType: InvoiceRecipient | null;
  dwelling: boolean | null;
  reverseCharge: boolean;
  withholding: string;
  guaranteeRate: string;
  guaranteeDate: string;
  dueManual: boolean;
  dueDate: string;
  operationDate: string;
  /** En un anticipo, lo cobrado con IVA incluido: de ahí salen la base y la cuota (RN-F-12). */
  grossAmount: string;
  advance: boolean;
  lines: LineForm[];
};

export type ScalarField = "withholding" | "guarantee" | "dueDate" | "operationDate" | "grossAmount";
export type ErrorKey = ScalarField | LineErrorKey;
export type ErrorCode = "percent" | "guarantee" | "date" | "amount" | LineErrorCode;

const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Las restas de la fase final las pone el servidor (RN-F-12): no son del formulario. */
export const isPriorLine = (l: InvoiceLine) => l.origin === "prior_invoice";

export function lineFromServer(line: InvoiceLine): LineForm {
  return {
    ...lineFieldsFrom(line),
    quoteLineId: line.quote_line_id,
    origin: line.origin,
  };
}

export function emptyLine(): LineForm {
  return { ...emptyLineFields(), quoteLineId: null, origin: null };
}

export function formFromInvoice(inv: Invoice): InvoiceForm {
  return {
    customerId: inv.customer.id,
    description: inv.description ?? "",
    recipientType: inv.recipient_type,
    dwelling: inv.dwelling_over_two_years,
    reverseCharge: inv.reverse_charge,
    withholding: toInput(inv.withholding_pct),
    guaranteeRate: toInput(inv.guarantee?.rate_pct),
    guaranteeDate: inv.guarantee?.due_date ?? "",
    dueManual: inv.due_date !== null,
    dueDate: inv.due_date ?? "",
    operationDate: inv.operation_date ?? "",
    grossAmount: toInput(inv.gross_amount, 2),
    advance: inv.gross_amount !== null,
    lines: inv.lines.filter((l) => !isPriorLine(l)).map(lineFromServer),
  };
}

/** Una línea nueva sin nada escrito no se guarda ni se valida: es un hueco por rellenar. */
export function isBlankNewLine(l: LineForm): boolean {
  return l.quoteLineId === null && l.amount === null && nothingWritten(l);
}

/** En una factura cada línea lleva precio: no hay «sin precio» como en un presupuesto. */
export const lineErrors = (l: LineForm) => lineFieldErrors(l, { priceRequired: true });

/** Un porcentaje mayor que 0 y menor que 100, como pide el dominio para la retención y la garantía. */
function percentError(text: string): boolean {
  if (isNegative(text)) return true;
  if (decimalProblem(text, PERCENT)) return true;
  const n = Number(parseDecimal(text, PERCENT));
  return !(n > 0 && n < 100);
}

/** Todos los errores del formulario, en el orden de la pantalla. */
export function formErrors(form: InvoiceForm): Map<ErrorKey, ErrorCode> {
  const out = new Map<ErrorKey, ErrorCode>();
  if (form.advance) {
    const amount = parseDecimal(form.grossAmount, MONEY);
    if (isNegative(form.grossAmount) || amount === null || !(Number(amount) > 0)) {
      out.set("grossAmount", "amount");
    }
  }
  if (!isBlank(form.withholding) && percentError(form.withholding))
    out.set("withholding", "percent");
  const hasGuarantee = !isBlank(form.guaranteeRate) || !isBlank(form.guaranteeDate);
  if (hasGuarantee && (percentError(form.guaranteeRate) || !DATE.test(form.guaranteeDate))) {
    out.set("guarantee", "guarantee");
  }
  if (form.dueManual && !isBlank(form.dueDate) && !DATE.test(form.dueDate))
    out.set("dueDate", "date");
  if (!isBlank(form.operationDate) && !DATE.test(form.operationDate)) {
    out.set("operationDate", "date");
  }
  const lines = form.lines.filter((l) => !isBlankNewLine(l));
  for (const [key, code] of lineErrorEntries(lines, lineErrors)) out.set(key, code);
  return out;
}

export function lineBody(l: LineForm): InvoiceLineBody {
  return {
    ...lineFieldsBody(l),
    unit_price: parseDecimal(l.unitPrice, MONEY) ?? l.unitPrice,
    quote_line_id: l.quoteLineId,
  };
}

/**
 * Cuerpo de `PUT /draft` (sin `lock_version`) y las claves de las líneas que lo componen, en
 * orden. El anticipo y, si sale de un presupuesto, el cliente, el destinatario y la vivienda se
 * devuelven tal cual: no se editan aquí.
 */
export function draftBody(
  invoice: Invoice,
  form: InvoiceForm,
): { body: Omit<InvoiceDraftBody, "lock_version">; keys: string[] } {
  const lines = form.lines.filter((l) => !isBlankNewLine(l));
  const business = form.recipientType === "business";
  const guarantee =
    isBlank(form.guaranteeRate) && isBlank(form.guaranteeDate)
      ? null
      : {
          rate_pct: parseDecimal(form.guaranteeRate, PERCENT) ?? form.guaranteeRate,
          due_date: form.guaranteeDate,
        };
  return {
    keys: lines.map((l) => l.key),
    body: {
      customer_id: invoice.quote ? invoice.customer.id : form.customerId,
      description: orNull(form.description),
      gross_amount:
        invoice.gross_amount === null
          ? null
          : (parseDecimal(form.grossAmount, MONEY) ?? invoice.gross_amount),
      lines: lines.map(lineBody),
      recipient_type: form.recipientType,
      dwelling_over_two_years: business || form.recipientType === null ? null : form.dwelling,
      reverse_charge: business && form.reverseCharge,
      withholding_pct: isBlank(form.withholding)
        ? null
        : (parseDecimal(form.withholding, PERCENT) ?? form.withholding),
      guarantee,
      operation_date: orNull(form.operationDate),
      due_date: form.dueManual ? orNull(form.dueDate) : null,
    },
  };
}
