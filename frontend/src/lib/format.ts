// Único módulo de formato de importes y fechas (es-ES, Intl). El frontend no calcula importes:
// recibe cadenas decimales de la API y solo las presenta.
const LOCALE = "es-ES";

const money = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "EUR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const date = new Intl.DateTimeFormat(LOCALE, { day: "2-digit", month: "2-digit", year: "numeric" });

/** «1210.00» → «1210,00 €» (con separador de millares desde 10.000). Cadena vacía si no hay valor. */
export function formatMoney(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  // NumberFormat acepta cadenas decimales exactas (ES2023): no pasan por float.
  return money.format(value as unknown as number);
}

/** Fecha ISO («2026-11-25» o con hora) → «25/11/2026». */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value);
  return Number.isNaN(d.getTime()) ? "" : date.format(d);
}
