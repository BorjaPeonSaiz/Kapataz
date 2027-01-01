// Único módulo de formato de importes y fechas (es-ES, Intl). El frontend no calcula importes:
// recibe cadenas decimales de la API y solo las presenta.
const LOCALE = "es-ES";

const money = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "EUR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
// Los precios de Claude son por millón de tokens y llevan hasta cuatro decimales.
const dollars = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});
const date = new Intl.DateTimeFormat(LOCALE, { day: "2-digit", month: "2-digit", year: "numeric" });

/** «1210.00» → «1210,00 €» (con separador de millares desde 10.000). Cadena vacía si no hay valor. */
export function formatMoney(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  // NumberFormat acepta cadenas decimales exactas (ES2023): no pasan por float.
  return money.format(value as unknown as number);
}

/** «3.5» → «3,50 US$»: lo que cuesta la IA. */
export const formatDollars = (value: string) => dollars.format(value as unknown as number);

/** Fecha ISO («2026-11-25» o con hora) → «25/11/2026». */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value);
  return Number.isNaN(d.getTime()) ? "" : date.format(d);
}

const dayMonth = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short" });
const dayMonthYear = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric",
  month: "short",
  year: "numeric",
});

function toDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Fecha ISO → «31 mar 2026» (mes abreviado). Cadena vacía si no hay valor o no es válida. */
export function formatDateMedium(value: string | null | undefined): string {
  const d = toDate(value);
  return d ? dayMonthYear.format(d) : "";
}

/**
 * Dos fechas ISO → «1 ene – 31 mar 2026»; el año va una sola vez si coincide («15 nov 2025 –
 * 31 mar 2026» si no). Cadena vacía si alguna no es válida.
 */
export function formatDateRange(from: string, to: string): string {
  const a = toDate(from);
  const b = toDate(to);
  if (!a || !b) return "";
  if (a.getFullYear() === b.getFullYear())
    return `${dayMonth.format(a)} – ${dayMonthYear.format(b)}`;
  return `${dayMonthYear.format(a)} – ${dayMonthYear.format(b)}`;
}

const dateLong = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric",
  month: "long",
  year: "numeric",
});

/** Fecha ISO → «1 de enero de 2027». Cadena vacía si no hay valor o no es válida. */
export function formatDateLong(value: string | null | undefined): string {
  const d = toDate(value);
  return d ? dateLong.format(d) : "";
}

const dayMonthLong = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "long" });

/**
 * El día que trae escrito un instante ISO, sin pasarlo a la hora del dispositivo: la IA se renueva
 * a las 00:00 de Madrid, y en Canarias saldría el día anterior.
 */
export function writtenDay(value: string | null | undefined): string {
  return value?.slice(0, 10) ?? "";
}

/** Fecha ISO → «1 de enero». Cadena vacía si no hay valor o no es válida. */
export function formatDayMonthLong(value: string | null | undefined): string {
  const d = toDate(value);
  return d ? dayMonthLong.format(d) : "";
}

const plain = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const quantity = new Intl.NumberFormat(LOCALE, {
  minimumFractionDigits: 0,
  maximumFractionDigits: 4,
});
const time = new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit" });

const ago = new Intl.RelativeTimeFormat(LOCALE, { numeric: "auto" });

/** Instante ISO → «ahora», «hace 5 minutos», «hace 3 horas», «ayer», «hace 12 días». */
export function formatAgo(value: string, now: number = Date.now()): string {
  const minutes = Math.floor((now - new Date(value).getTime()) / 60_000);
  if (Number.isNaN(minutes)) return "";
  // Un reloj algo atrasado no puede dar «dentro de 2 minutos».
  if (minutes < 1) return ago.format(0, "second");
  if (minutes < 60) return ago.format(-minutes, "minute");
  if (minutes < 24 * 60) return ago.format(-Math.floor(minutes / 60), "hour");
  return ago.format(-Math.floor(minutes / (24 * 60)), "day");
}

/** «38.5» → «38,50», sin símbolo de moneda (rangos «38,00–52,00 €»). */
export function formatNumber(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  return plain.format(value as unknown as number);
}

/** Cantidad o porcentaje decimal sin ceros de más: «3.0000» → «3», «2.5» → «2,5». */
export function formatQuantity(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  return quantity.format(value as unknown as number);
}

/** Fecha con hora ISO → «18:42». */
export function formatTime(value: string | Date | null | undefined): string {
  if (!value) return "";
  const d = value instanceof Date ? value : new Date(value);
  return Number.isNaN(d.getTime()) ? "" : time.format(d);
}

/** Instante ISO → «1 ene 2027, 18:42». */
export const formatInstant = (value: string) => `${formatDateMedium(value)}, ${formatTime(value)}`;
