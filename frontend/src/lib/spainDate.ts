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
