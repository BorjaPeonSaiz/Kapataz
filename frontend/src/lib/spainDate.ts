// Fechas de calendario en España («2026-12-17»), para los campos de fecha y los periodos del
// libro. El servidor vuelve a comprobarlas: aquí solo se proponen y se avisa antes de enviar.
const ISO_DAY = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Europe/Madrid",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** Hoy en España, como «AAAA-MM-DD». */
export function spainToday(now: Date = new Date()): string {
  return ISO_DAY.format(now);
}

export type Quarter = { year: number; quarter: 1 | 2 | 3 | 4 };

/** El trimestre de un día «AAAA-MM-DD». */
export function quarterOf(day: string): Quarter {
  const [year, month] = day.split("-").map(Number) as [number, number];
  return { year, quarter: (Math.floor((month - 1) / 3) + 1) as Quarter["quarter"] };
}

/** El trimestre anterior a ese. */
export function previousQuarter({ year, quarter }: Quarter): Quarter {
  return quarter === 1
    ? { year: year - 1, quarter: 4 }
    : { year, quarter: (quarter - 1) as 1 | 2 | 3 };
}

const LAST_DAY = ["03-31", "06-30", "09-30", "12-31"] as const;

/** Primer y último día de un trimestre. */
export function quarterRange({ year, quarter }: Quarter): { start: string; end: string } {
  const first = String((quarter - 1) * 3 + 1).padStart(2, "0");
  return { start: `${year}-${first}-01`, end: `${year}-${LAST_DAY[quarter - 1]}` };
}

/**
 * El mismo día `months` meses después; si ese mes es más corto, su último día (31 de agosto más
 * 6 meses, 28 o 29 de febrero). Sin `Date`, para que no influya la zona horaria del dispositivo.
 */
export function addMonths(day: string, months: number): string {
  const [year, month, date] = day.split("-").map(Number) as [number, number, number];
  const index = year * 12 + (month - 1) + months;
  const y = Math.floor(index / 12);
  const m = (index % 12) + 1;
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${y}-${pad(m)}-${pad(Math.min(date, last))}`;
}
