// Formulario del borrador de factura (docs/08 §8.2): pasa la factura del servidor a campos de
// texto, valida lo que se puede validar sin calcular nada y arma el cuerpo de `PUT /draft`. Los
// importes de línea y los totales nunca salen de aquí: los pone el servidor (RN-02, CA-FA-19).
import {
  decimalProblem,
  isBlank,
  MONEY,
  parseDecimal,
  PERCENT,
  QUANTITY,
  toInput,
  type DecimalProblem,
} from "@/lib/decimal";
import type {
  Invoice,
  InvoiceDraftBody,
  InvoiceLine,
  InvoiceLineBody,
  InvoiceRecipient,
} from "./api";

export type LineForm = {
  /** Identificador local estable (no es del servidor: las líneas de factura no tienen id). */
  key: string;
  description: string;
  quantity: string;
  unit: string;
  unitPrice: string;
  discount: string;
  isMaterial: boolean;
  outsideWorks: boolean;
  /** La línea del presupuesto de la que sale; sin ella, en una factura de un presupuesto, es
   *  trabajo adicional (lo decide el servidor). */
  quoteLineId: string | null;
  // Lo que pone el servidor y la persona no edita:
  amount: string | null;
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

export type LineField = "description" | "quantity" | "unitPrice" | "discount";
export type ScalarField = "withholding" | "guarantee" | "dueDate" | "operationDate" | "grossAmount";
export type ErrorKey = ScalarField | `line:${string}:${LineField}`;
export type ErrorCode =
  | "concept"
  | "quantity"
  | "price"
  | "discount"
  | "percent"
  | "guarantee"
  | "date"
  | "amount"
  | DecimalProblem;

const DATE = /^\d{4}-\d{2}-\d{2}$/;

let counter = 0;
const newKey = () => `il${++counter}`;

/** Las restas de la fase final las pone el servidor (RN-F-12): no son del formulario. */
export const isPriorLine = (l: InvoiceLine) => l.origin === "prior_invoice";

export function lineFromServer(line: InvoiceLine): LineForm {
  return {
    key: newKey(),
    description: line.description,
    quantity: toInput(line.quantity),
    unit: line.unit ?? "",
    unitPrice: toInput(line.unit_price, 2),
    discount: toInput(line.discount_pct),
    isMaterial: line.is_material,
    outsideWorks: line.outside_works,
    quoteLineId: line.quote_line_id,
    amount: line.amount,
    origin: line.origin,
  };
}

export function emptyLine(): LineForm {
  return {
    key: newKey(),
    description: "",
    quantity: "1",
    unit: "ud",
    unitPrice: "",
    discount: "",
    isMaterial: false,
    outsideWorks: false,
    quoteLineId: null,
    amount: null,
    origin: null,
  };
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
  return (
    l.quoteLineId === null &&
    l.amount === null &&
    isBlank(l.description) &&
    isBlank(l.unitPrice) &&
    isBlank(l.discount)
  );
}

const negative = (text: string) => text.trim().startsWith("-");

export function lineErrors(l: LineForm): Partial<Record<LineField, ErrorCode>> {
  const errors: Partial<Record<LineField, ErrorCode>> = {};
  if (isBlank(l.description)) errors.description = "concept";

  if (isBlank(l.quantity) || negative(l.quantity)) errors.quantity = "quantity";
  else {
    const problem = decimalProblem(l.quantity, QUANTITY);
    if (problem) errors.quantity = problem;
    else if (Number(parseDecimal(l.quantity, QUANTITY)) <= 0) errors.quantity = "quantity";
  }

  // En una factura cada línea lleva precio: no hay «sin precio» como en un presupuesto.
  if (isBlank(l.unitPrice) || negative(l.unitPrice)) errors.unitPrice = "price";
  else {
    const problem = decimalProblem(l.unitPrice, MONEY);
    if (problem) errors.unitPrice = problem;
  }

  if (!isBlank(l.discount)) {
    const problem = negative(l.discount) ? "discount" : decimalProblem(l.discount, PERCENT);
    if (problem) errors.discount = problem === "tooBig" ? "discount" : problem;
    else if (Number(parseDecimal(l.discount, PERCENT)) > 100) errors.discount = "discount";
  }
  return errors;
}

/** Un porcentaje mayor que 0 y menor que 100, como pide el dominio para la retención y la garantía. */
function percentError(text: string): boolean {
  if (negative(text)) return true;
  if (decimalProblem(text, PERCENT)) return true;
  const n = Number(parseDecimal(text, PERCENT));
  return !(n > 0 && n < 100);
}

/** Todos los errores del formulario, en el orden de la pantalla. */
export function formErrors(form: InvoiceForm): Map<ErrorKey, ErrorCode> {
  const out = new Map<ErrorKey, ErrorCode>();
  if (form.advance) {
    const amount = parseDecimal(form.grossAmount, MONEY);
    if (negative(form.grossAmount) || amount === null || !(Number(amount) > 0)) {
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
  for (const line of form.lines) {
    if (isBlankNewLine(line)) continue;
    const errors = lineErrors(line);
    for (const field of ["description", "quantity", "unitPrice", "discount"] as const) {
      const code = errors[field];
      if (code) out.set(`line:${line.key}:${field}`, code);
    }
  }
  return out;
}

const orNull = (text: string): string | null => (isBlank(text) ? null : text.trim());

export function lineBody(l: LineForm): InvoiceLineBody {
  return {
    description: l.description.trim(),
    quantity: parseDecimal(l.quantity, QUANTITY) ?? l.quantity,
    unit: orNull(l.unit),
    unit_price: parseDecimal(l.unitPrice, MONEY) ?? l.unitPrice,
    discount_pct: isBlank(l.discount) ? null : parseDecimal(l.discount, PERCENT),
    is_material: l.isMaterial,
    outside_works: l.outsideWorks,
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
