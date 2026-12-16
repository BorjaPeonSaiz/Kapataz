// Formulario de un concepto del catálogo (docs/07 §9.2): concepto, unidad, precio de referencia
// sin IVA (obligatorio y mayor que 0) y «Es material».
import { decimalProblem, isBlank, MONEY, parseDecimal, toInput } from "@/lib/decimal";
import type { CatalogItem, CatalogItemBody } from "./api";

export type CatalogDraft = { concept: string; unit: string; price: string; isMaterial: boolean };
export type CatalogErrors = {
  concept?: "errorName";
  price?: "errorPrice" | "errorNumber" | "errorDecimals" | "errorTooBig";
};

export const emptyCatalogDraft = (): CatalogDraft => ({
  concept: "",
  unit: "ud",
  price: "",
  isMaterial: false,
});

export function draftFromItem(item: CatalogItem): CatalogDraft {
  return {
    concept: item.concept,
    unit: item.unit,
    price: toInput(item.reference_price, 2),
    isMaterial: item.is_material,
  };
}

export function catalogErrors(d: CatalogDraft): CatalogErrors {
  const errors: CatalogErrors = {};
  if (isBlank(d.concept)) errors.concept = "errorName";
  const problem = decimalProblem(d.price, MONEY);
  if (isBlank(d.price)) errors.price = "errorPrice";
  else if (problem === "number") errors.price = "errorNumber";
  else if (problem === "tooBig") errors.price = "errorTooBig";
  else if (problem) errors.price = "errorDecimals";
  else if (Number(parseDecimal(d.price, MONEY)) <= 0) errors.price = "errorPrice";
  return errors;
}

export function catalogBody(d: CatalogDraft): CatalogItemBody {
  return {
    concept: d.concept.trim(),
    unit: d.unit,
    reference_price: parseDecimal(d.price, MONEY) ?? d.price,
    is_material: d.isMaterial,
  };
}

export const sameDraft = (a: CatalogDraft, b: CatalogDraft) =>
  a.concept === b.concept &&
  a.unit === b.unit &&
  a.price === b.price &&
  a.isMaterial === b.isMaterial;
