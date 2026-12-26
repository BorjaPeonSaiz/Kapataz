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
  emptyLineFields,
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
import { isBlank, MONEY, parseDecimal } from "@/lib/decimal";

export type LineForm = LineFields & {
  /** Id de la línea en el servidor; `null` si aún no se ha guardado. */
  id: string | null;
  /** Concepto del catálogo del que sale una línea nueva (solo se envía mientras `id` es null). */
  catalogItemId: string | null;
  /** Pide al servidor el precio de este concepto en el próximo guardado (`use_proposal`). */
  useProposal: boolean;
  /** Concepto y unidad para los que ya se pidió: no se vuelve a pedir si la persona lo borra. */
  proposedFor: string | null;
  // Lo que pone el servidor y la persona no edita:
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

/** Clave de un error: `validityDays` o `line:{key}:{campo}`. */
export type ErrorKey = "validityDays" | LineErrorKey;
export type ErrorCode = "validityDays" | LineErrorCode;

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

export function lineFromServer(line: QuoteLine): LineForm {
  return {
    ...lineFieldsFrom(line),
    id: line.id,
    catalogItemId: null,
    useProposal: false,
    proposedFor: proposalMark({ description: line.description, unit: line.unit ?? "" }),
    priceSource: line.price_source,
    replaced: line.replaced_proposal,
  };
}

export function emptyLine(): LineForm {
  return {
    ...emptyLineFields(),
    id: null,
    catalogItemId: null,
    useProposal: false,
    proposedFor: null,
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
  return l.id === null && l.catalogItemId === null && nothingWritten(l);
}

/** Una línea sin precio se guarda: se puede poner más tarde. */
export const lineErrors = (l: LineForm) => lineFieldErrors(l, { priceRequired: false });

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
  const lines = form.lines.filter((l) => !isBlankNewLine(l));
  for (const [key, code] of lineErrorEntries(lines, lineErrors)) out.set(key, code);
  return out;
}

export function lineBody(l: LineForm): QuoteLineBody {
  return {
    ...(l.id ? { id: l.id } : {}),
    ...lineFieldsBody(l),
    unit_price: isBlank(l.unitPrice) ? null : parseDecimal(l.unitPrice, MONEY),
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
