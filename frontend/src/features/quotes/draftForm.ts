// Formulario del borrador (docs/07 §5): pasa de la versión del servidor a campos de texto, valida
// lo que se puede validar sin calcular nada y arma el cuerpo de `PUT /draft`. Los importes de
// línea y los totales nunca salen de aquí: los pone el servidor (RN-02).
import type {
  PriceSource,
  QuoteDraftBody,
  QuoteLine,
  QuoteLineBody,
  QuoteVersion,
  RecipientType,
  ReplacedProposal,
} from "./api";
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

export type LineForm = {
  /** Identificador local estable (no es el del servidor). */
  key: string;
  /** Id de la línea en el servidor; `null` si aún no se ha guardado. */
  id: string | null;
  description: string;
  quantity: string;
  unit: string;
  unitPrice: string;
  discount: string;
  isMaterial: boolean;
  outsideWorks: boolean;
  /** Concepto del catálogo del que sale una línea nueva (solo se envía mientras `id` es null). */
  catalogItemId: string | null;
  /** Pide al servidor el precio de este concepto en el próximo guardado (`use_proposal`). */
  useProposal: boolean;
  /** Concepto y unidad para los que ya se pidió: no se vuelve a pedir si la persona lo borra. */
  proposedFor: string | null;
  // Lo que pone el servidor y la persona no edita:
  amount: string | null;
  priceSource: PriceSource;
  replaced: ReplacedProposal | null;
};

export type DraftForm = {
  subject: string;
  recipientType: RecipientType | null;
  dwelling: boolean | null;
  validityDays: string;
  conditions: string;
  lines: LineForm[];
};

export type LineField = "description" | "quantity" | "unitPrice" | "discount";
/** Clave de un error: `validityDays` o `line:{key}:{campo}`. */
export type ErrorKey = "validityDays" | `line:${string}:${LineField}`;
export type ErrorCode =
  "concept" | "quantity" | "price" | "discount" | "validityDays" | DecimalProblem;

export const NO_SOURCE: PriceSource = {
  kind: "none",
  sample_count: null,
  min: null,
  max: null,
  excluded_count: null,
  reference_id: null,
  reference_kind: null,
  reference_number: null,
};

/** Con qué se busca el precio de una línea: si cambia, se puede volver a pedir. */
export const proposalMark = (l: Pick<LineForm, "description" | "unit">) =>
  `${l.description.trim()}|${l.unit}`;

let counter = 0;
export const newKey = () => `l${++counter}`;

export function lineFromServer(line: QuoteLine): LineForm {
  return {
    key: newKey(),
    id: line.id,
    description: line.description,
    quantity: toInput(line.quantity),
    unit: line.unit ?? "",
    unitPrice: toInput(line.unit_price, 2),
    discount: toInput(line.discount_pct),
    isMaterial: line.is_material,
    outsideWorks: line.outside_works,
    catalogItemId: null,
    useProposal: false,
    proposedFor: proposalMark({ description: line.description, unit: line.unit ?? "" }),
    amount: line.amount,
    priceSource: line.price_source,
    replaced: line.replaced_proposal,
  };
}

export function emptyLine(): LineForm {
  return {
    key: newKey(),
    id: null,
    description: "",
    quantity: "1",
    unit: "ud",
    unitPrice: "",
    discount: "",
    isMaterial: false,
    outsideWorks: false,
    catalogItemId: null,
    useProposal: false,
    proposedFor: null,
    amount: null,
    priceSource: NO_SOURCE,
    replaced: null,
  };
}

export function formFromVersion(v: QuoteVersion): DraftForm {
  return {
    subject: v.subject ?? "",
    recipientType: v.recipient_type,
    dwelling: v.dwelling_over_two_years,
    validityDays: String(v.validity_days),
    conditions: v.conditions ?? "",
    lines: v.lines.map(lineFromServer),
  };
}

/** Una línea nueva sin nada escrito no se guarda ni se valida: es un hueco por rellenar. */
export function isBlankNewLine(l: LineForm): boolean {
  return (
    l.id === null &&
    l.catalogItemId === null &&
    isBlank(l.description) &&
    isBlank(l.unitPrice) &&
    isBlank(l.discount)
  );
}

export function lineErrors(l: LineForm): Partial<Record<LineField, ErrorCode>> {
  const errors: Partial<Record<LineField, ErrorCode>> = {};
  if (isBlank(l.description)) errors.description = "concept";

  const negative = (text: string) => text.trim().startsWith("-");
  if (isBlank(l.quantity) || negative(l.quantity)) errors.quantity = "quantity";
  else {
    const problem = decimalProblem(l.quantity, QUANTITY);
    if (problem) errors.quantity = problem;
    else if (Number(parseDecimal(l.quantity, QUANTITY)) <= 0) errors.quantity = "quantity";
  }

  if (!isBlank(l.unitPrice)) {
    const problem = negative(l.unitPrice) ? "price" : decimalProblem(l.unitPrice, MONEY);
    if (problem) errors.unitPrice = problem;
  }

  if (!isBlank(l.discount)) {
    const problem = negative(l.discount) ? "discount" : decimalProblem(l.discount, PERCENT);
    if (problem) errors.discount = problem === "tooBig" ? "discount" : problem;
    else if (Number(parseDecimal(l.discount, PERCENT)) > 100) errors.discount = "discount";
  }
  return errors;
}

export function validityError(form: DraftForm): boolean {
  const days = form.validityDays.trim();
  if (!/^\d+$/.test(days)) return true;
  const n = Number(days);
  return n < 1 || n > 365;
}

/** Todos los errores del formulario (en el orden de la pantalla). */
export function formErrors(form: DraftForm): Map<ErrorKey, ErrorCode> {
  const out = new Map<ErrorKey, ErrorCode>();
  if (validityError(form)) out.set("validityDays", "validityDays");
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

export function lineBody(l: LineForm): QuoteLineBody {
  return {
    ...(l.id ? { id: l.id } : {}),
    description: l.description.trim(),
    quantity: parseDecimal(l.quantity, QUANTITY) ?? l.quantity,
    unit: orNull(l.unit),
    unit_price: isBlank(l.unitPrice) ? null : parseDecimal(l.unitPrice, MONEY),
    discount_pct: isBlank(l.discount) ? null : parseDecimal(l.discount, PERCENT),
    is_material: l.isMaterial,
    outside_works: l.outsideWorks,
    ...(l.id === null && l.catalogItemId ? { catalog_item_id: l.catalogItemId } : {}),
    // El precio, la mediana y su rango los calcula el servidor (RN-02, ADR-023).
    use_proposal: l.useProposal && isBlank(l.unitPrice),
  };
}

/** Cuerpo de `PUT /draft` (sin `lock_version`) y las claves de las líneas que lo componen, en orden. */
export function draftBody(form: DraftForm): {
  body: Omit<QuoteDraftBody, "lock_version">;
  keys: string[];
} {
  const lines = form.lines.filter((l) => !isBlankNewLine(l));
  return {
    keys: lines.map((l) => l.key),
    body: {
      subject: orNull(form.subject),
      conditions: orNull(form.conditions),
      validity_days: Number(form.validityDays),
      recipient_type: form.recipientType,
      dwelling_over_two_years: form.recipientType === "business" ? null : form.dwelling,
      lines: lines.map(lineBody),
    },
  };
}
