// Entrada de decimales de los formularios: se acepta coma o punto y al servidor va un texto
// decimal con punto. Aquí solo se valida y se normaliza el texto; no se calcula ningún importe.
const DECIMAL = /^\d+(?:[.,]\d{1,4})?$/;

/** «12,50» → «12.50». `null` si está vacío o no es un número. */
export function parseDecimal(input: string): string | null {
  const text = input.trim();
  if (!DECIMAL.test(text)) return null;
  return text.replace(",", ".");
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
