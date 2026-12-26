// Lo común de una línea editable, sea de presupuesto o de factura (docs/07 §5.4, docs/08 §8.2):
// los campos de texto, su paso desde el servidor y hacia él, y la validación. Aquí no se calcula
// ningún importe: los pone el servidor (RN-02). Cada documento añade lo suyo a `LineFields`.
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

export type LineFields = {
  /** Identificador local estable (no es el del servidor). */
  key: string;
  description: string;
  quantity: string;
  unit: string;
  unitPrice: string;
  discount: string;
  isMaterial: boolean;
  outsideWorks: boolean;
  /** Importe que pone el servidor; la persona no lo edita. */
  amount: string | null;
};

export const LINE_FIELDS = ["description", "quantity", "unitPrice", "discount"] as const;
/** Campos de una línea que pueden tener un error. */
export type LineField = (typeof LINE_FIELDS)[number];
export type LineErrorKey = `line:${string}:${LineField}`;
export type LineErrorCode = "concept" | "quantity" | "price" | "discount" | DecimalProblem;

let counter = 0;
const newKey = () => `l${++counter}`;

export function lineFieldsFrom(line: {
  description: string;
  quantity: string;
  unit: string | null;
  unit_price: string | null;
  discount_pct: string | null;
  is_material: boolean;
  outside_works: boolean;
  amount: string | null;
}): LineFields {
  return {
    key: newKey(),
    description: line.description,
    quantity: toInput(line.quantity),
    unit: line.unit ?? "",
    unitPrice: toInput(line.unit_price, 2),
    discount: toInput(line.discount_pct),
    isMaterial: line.is_material,
    outsideWorks: line.outside_works,
    amount: line.amount,
  };
}

export function emptyLineFields(): LineFields {
  return {
    key: newKey(),
    description: "",
    quantity: "1",
    unit: "ud",
    unitPrice: "",
    discount: "",
    isMaterial: false,
    outsideWorks: false,
    amount: null,
  };
}

/** Sin concepto, precio ni descuento: si además es nueva, es un hueco por rellenar. */
export const nothingWritten = (l: LineFields): boolean =>
  isBlank(l.description) && isBlank(l.unitPrice) && isBlank(l.discount);

export const isNegative = (text: string): boolean => text.trim().startsWith("-");
export const orNull = (text: string): string | null => (isBlank(text) ? null : text.trim());

export function lineFieldErrors(
  l: LineFields,
  { priceRequired }: { priceRequired: boolean },
): Partial<Record<LineField, LineErrorCode>> {
  const errors: Partial<Record<LineField, LineErrorCode>> = {};
  if (isBlank(l.description)) errors.description = "concept";

  if (isBlank(l.quantity) || isNegative(l.quantity)) errors.quantity = "quantity";
  else {
    const problem = decimalProblem(l.quantity, QUANTITY);
    if (problem) errors.quantity = problem;
    else if (Number(parseDecimal(l.quantity, QUANTITY)) <= 0) errors.quantity = "quantity";
  }

  if (isBlank(l.unitPrice)) {
    if (priceRequired) errors.unitPrice = "price";
  } else {
    const problem = isNegative(l.unitPrice) ? "price" : decimalProblem(l.unitPrice, MONEY);
    if (problem) errors.unitPrice = problem;
  }

  if (!isBlank(l.discount)) {
    const problem = isNegative(l.discount) ? "discount" : decimalProblem(l.discount, PERCENT);
    if (problem) errors.discount = problem === "tooBig" ? "discount" : problem;
    else if (Number(parseDecimal(l.discount, PERCENT)) > 100) errors.discount = "discount";
  }
  return errors;
}

/** Los errores de las líneas con su clave, en el orden de la pantalla. */
export function lineErrorEntries<L extends LineFields>(
  lines: L[],
  errorsOf: (line: L) => Partial<Record<LineField, LineErrorCode>>,
): [LineErrorKey, LineErrorCode][] {
  return lines.flatMap((line) => {
    const errors = errorsOf(line);
    return LINE_FIELDS.flatMap((field): [LineErrorKey, LineErrorCode][] => {
      const code = errors[field];
      return code ? [[`line:${line.key}:${field}`, code]] : [];
    });
  });
}

/** Lo que se manda igual en todos los documentos; el precio y lo propio los pone cada uno. */
export function lineFieldsBody(l: LineFields) {
  return {
    description: l.description.trim(),
    quantity: parseDecimal(l.quantity, QUANTITY) ?? l.quantity,
    unit: orNull(l.unit),
    discount_pct: isBlank(l.discount) ? null : parseDecimal(l.discount, PERCENT),
    is_material: l.isMaterial,
    outside_works: l.outsideWorks,
  };
}
