// Entrada de decimales de los formularios: se acepta coma o punto y al servidor va un texto
// decimal con punto. Aquí solo se valida y se normaliza el texto; no se calcula ningún importe.
// Es el único analizador de la SPA: «1.500» tiene que valer lo mismo en todas las pantallas.

/** Cifras que admite el servidor en cada tipo de campo (los patrones de la API). */
export type DecimalLimits = { integers: number; decimals: number };
export const MONEY: DecimalLimits = { integers: 8, decimals: 2 };
export const QUANTITY: DecimalLimits = { integers: 6, decimals: 3 };
export const PERCENT: DecimalLimits = { integers: 3, decimals: 2 };

export type DecimalProblem = "number" | "decimals2" | "decimals3" | "tooBig";

/**
 * Lo escrito → cadena decimal con punto («1.210,50» → «1210.50», «12,5» → «12.5»). Sin coma,
 * `1.210` y `1.210.000` (grupos de tres) son millares; `1.5`, `12.50` y `0.125` son decimales.
 * Si el texto no es un número, se devuelve tal cual.
 */
export function normalizeDecimal(input: string): string {
  const t = input.trim().replace(/[\s€%]/g, "");
  if (t === "") return "";
  let out = t;
  if (t.includes(",")) out = t.replace(/\./g, "").replace(",", ".");
  else if (/^-?[1-9]\d{0,2}(\.\d{3})+$/.test(t)) out = t.replace(/\./g, "");
  return /^-?\d+(\.\d+)?$/.test(out) ? out : t;
}

/** Por qué no vale lo escrito, o `null` si vale. El vacío y el signo los mira cada formulario. */
export function decimalProblem(input: string, limits: DecimalLimits): DecimalProblem | null {
  const match = /^0*(\d+?)(?:\.(\d+))?$/.exec(normalizeDecimal(input));
  if (!match) return "number";
  if ((match[2]?.length ?? 0) > limits.decimals) {
    return limits.decimals === 3 ? "decimals3" : "decimals2";
  }
  return match[1]!.length > limits.integers ? "tooBig" : null;
}

/** «12,50» → «12.50». `null` si está vacío o el servidor no lo admitiría. */
export function parseDecimal(input: string, limits: DecimalLimits): string | null {
  if (decimalProblem(input, limits) !== null) return null;
  return normalizeDecimal(input).replace(/^0+(?=\d)/, "");
}

export function isBlank(input: string): boolean {
  return input.trim() === "";
}

/**
 * Texto de un campo a partir del decimal del servidor: «45.0000» → «45,00» con `minDecimals` 2,
 * «3.0000» → «3» con 0. Solo presentación.
 */
export function toInput(value: string | null | undefined, minDecimals = 0): string {
  if (value === null || value === undefined || value === "") return "";
  const [int = "", frac = ""] = value.split(".");
  let decimals = frac;
  while (decimals.length > minDecimals && decimals.endsWith("0")) decimals = decimals.slice(0, -1);
  while (decimals.length < minDecimals) decimals += "0";
  return decimals ? `${int},${decimals}` : int;
}
