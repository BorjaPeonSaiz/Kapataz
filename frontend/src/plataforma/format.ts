// Los números que se escriben y se leen en la zona. Los importes y las fechas, en lib/format.ts.
import { formatQuantity } from "@/lib/format";

export const formatTokens = (value: number | string) => formatQuantity(String(value));

const MAX_TOKENS = 1_000_000_000_000_000;

/** «2.000.000» o «2 000 000» → 2000000. Nulo si no es un límite válido. */
export function parseTokens(text: string): number | null {
  const digits = text.trim().replace(/[.\s]/g, "");
  if (!/^\d{1,16}$/.test(digits)) return null;
  const value = Number(digits);
  return value >= 1 && value <= MAX_TOKENS ? value : null;
}

/** «3,5» → «3.5», como lo pide la API. Nulo si no es un precio válido. */
export function parsePrice(text: string): string | null {
  const value = text.trim().replace(",", ".");
  return /^\d{1,4}(\.\d{1,4})?$/.test(value) && /[1-9]/.test(value) ? value : null;
}
