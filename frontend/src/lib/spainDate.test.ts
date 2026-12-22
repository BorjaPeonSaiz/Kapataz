import { describe, expect, it } from "vitest";
import { addMonths, spainToday } from "./spainDate";

describe("fechas de calendario en España", () => {
  it("hoy es el día de Madrid, no el del dispositivo req('RF-FA-15')", () => {
    // 23:30 UTC del 31 de diciembre ya es 1 de enero en Madrid.
    expect(spainToday(new Date("2026-12-31T23:30:00Z"))).toBe("2027-01-01");
  });

  it.each([
    ["2026-01-15", 6, "2026-07-15"],
    ["2026-08-31", 6, "2027-02-28"],
    ["2027-08-31", 6, "2028-02-29"],
    ["2026-12-31", 12, "2027-12-31"],
    ["2026-10-31", 1, "2026-11-30"],
  ])(
    "R8-F-14: %s más %i meses es %s, sin pasar al mes siguiente req('RF-FA-15')",
    (day, months, expected) => {
      expect(addMonths(day, months)).toBe(expected);
    },
  );
});
