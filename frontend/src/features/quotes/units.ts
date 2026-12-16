// Unidades de una línea y de un concepto del catálogo (docs/07 §5.4): lo que se guarda es el
// texto que ve la persona; las claves de i18n solo dan el nombre accesible.
export const UNIT_VALUES = {
  ud: "ud",
  m: "m",
  m2: "m²",
  m3: "m³",
  kg: "kg",
  l: "l",
  h: "h",
  day: "día",
  lot: "partida",
} as const;

type T = (key: string) => string;

/** Las unidades conocidas y, si la actual es otra (un dato antiguo), también esa. */
export function unitChoices(current: string | null | undefined): string[] {
  const known: string[] = Object.values(UNIT_VALUES);
  return current && !known.includes(current) ? [...known, current] : known;
}

export function unitLabel(t: T, value: string): string {
  const key = (Object.keys(UNIT_VALUES) as (keyof typeof UNIT_VALUES)[]).find(
    (k) => UNIT_VALUES[k] === value,
  );
  return key ? t(`quotes.lines.units.${key}`) : value;
}
