// Estado editable de la extracción. Todo son cadenas (lo que escribe la persona); al guardar
// se normalizan y se envía el objeto completo (PUT .../extraction). No se calcula ningún importe.
import type { ExtractionValues } from "./api";

/** Máximo de caracteres del asunto (`maxLength` del contrato). */
export const SUBJECT_MAX_LENGTH = 200;

export interface PartyForm {
  name: string;
  tax_id: string;
  address: string;
}
export interface LineForm {
  concept: string;
  quantity: string;
  unit: string;
  unit_price: string;
  discount: string;
  amount: string;
  vat_rate: string;
}
export interface VatForm {
  rate: string;
  base: string;
  amount: string;
}
export interface ExtractionForm {
  number: string;
  issue_date: string;
  valid_until: string;
  due_date: string;
  subject: string;
  issuer: PartyForm;
  customer: PartyForm;
  lines: LineForm[];
  vat_breakdown: VatForm[];
  reverse_charge: boolean;
  withholding_rate: string;
  withholding_amount: string;
  guarantee_rate: string;
  guarantee_amount: string;
  total: string;
  amount_due: string;
}

const s = (v: string | null | undefined) => v ?? "";
/** Decimal de la API («1210.50») → como se escribe en España («1210,50»). */
const d = (v: string | null | undefined) => (v ?? "").replace(".", ",");

export function emptyLine(): LineForm {
  return {
    concept: "",
    quantity: "",
    unit: "",
    unit_price: "",
    discount: "",
    amount: "",
    vat_rate: "",
  };
}

export function fromValues(v: ExtractionValues): ExtractionForm {
  const party = (p: ExtractionValues["issuer"]): PartyForm => ({
    name: s(p?.name),
    tax_id: s(p?.tax_id),
    address: s(p?.address),
  });
  return {
    number: s(v.number),
    issue_date: s(v.issue_date),
    valid_until: s(v.valid_until),
    due_date: s(v.due_date),
    subject: s(v.subject),
    issuer: party(v.issuer),
    customer: party(v.customer),
    lines: (v.lines ?? []).map((l) => ({
      concept: s(l.concept),
      quantity: d(l.quantity),
      unit: s(l.unit),
      unit_price: d(l.unit_price),
      discount: d(l.discount),
      amount: d(l.amount),
      vat_rate: d(l.vat_rate),
    })),
    vat_breakdown: (v.vat_breakdown ?? []).map((r) => ({
      rate: d(r.rate),
      base: d(r.base),
      amount: d(r.amount),
    })),
    reverse_charge: v.reverse_charge === true,
    withholding_rate: d(v.withholding_rate),
    withholding_amount: d(v.withholding_amount),
    guarantee_rate: d(v.guarantee_rate),
    guarantee_amount: d(v.guarantee_amount),
    total: d(v.total),
    amount_due: d(v.amount_due),
  };
}

/**
 * Lo escrito → cadena decimal con punto («1.210,50» → «1210.50», «12,5» → «12.5»). Sin coma,
 * `1.210` y `1.210.000` (grupos de tres) son millares; `1.5` y `12.50` son decimales.
 * Si el texto no es un número, se devuelve tal cual para que el servidor lo rechace con 422.
 */
export function normalizeDecimal(input: string): string {
  const t = input.trim().replace(/[\s€%]/g, "");
  if (t === "") return "";
  let out = t;
  if (t.includes(",")) out = t.replace(/\./g, "").replace(",", ".");
  else if (/^-?\d{1,3}(\.\d{3})+$/.test(t)) out = t.replace(/\./g, "");
  return /^-?\d+(\.\d+)?$/.test(out) ? out : t;
}

const text = (v: string) => (v.trim() === "" ? null : v.trim());
const dec = (v: string) => (v.trim() === "" ? null : normalizeDecimal(v));

export function toValues(f: ExtractionForm): ExtractionValues {
  const party = (p: PartyForm) => ({
    name: text(p.name),
    tax_id: text(p.tax_id),
    address: text(p.address),
  });
  return {
    number: text(f.number),
    issue_date: text(f.issue_date),
    valid_until: text(f.valid_until),
    due_date: text(f.due_date),
    subject: text(f.subject),
    issuer: party(f.issuer),
    customer: party(f.customer),
    lines: f.lines.map((l) => ({
      concept: text(l.concept),
      quantity: dec(l.quantity),
      unit: text(l.unit),
      unit_price: dec(l.unit_price),
      discount: dec(l.discount),
      amount: dec(l.amount),
      vat_rate: dec(l.vat_rate),
    })),
    vat_breakdown: f.vat_breakdown.map((r) => ({
      rate: dec(r.rate),
      base: dec(r.base),
      amount: dec(r.amount),
    })),
    reverse_charge: f.reverse_charge,
    withholding_rate: dec(f.withholding_rate),
    withholding_amount: dec(f.withholding_amount),
    guarantee_rate: dec(f.guarantee_rate),
    guarantee_amount: dec(f.guarantee_amount),
    total: dec(f.total),
    amount_due: dec(f.amount_due),
  };
}

/** `loc` de un FieldError de FastAPI (`["body","lines",0,"amount"]`) → ruta `lines[0].amount`. */
export function locToPath(loc: (string | number)[]): string {
  const parts = loc[0] === "body" ? loc.slice(1) : loc;
  let out = "";
  for (const p of parts) {
    if (typeof p === "number") out += `[${p}]`;
    else out += out ? `.${p}` : p;
  }
  return out;
}

/** Id estable del control de un campo, para «Ir al dato» y aria-describedby. */
export function fieldId(path: string): string {
  return `f-${path.replace(/[^A-Za-z0-9]+/g, "-").replace(/-$/, "")}`;
}
