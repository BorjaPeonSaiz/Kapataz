import { describe, expect, it } from "vitest";
import { formatDate, formatMoney } from "./format";

const nbsp = (s: string) => s.split(String.fromCharCode(160)).join(" ");

describe("formato es-ES", () => {
  it("importes con coma decimal y símbolo, sin pasar por float req('RNF-11')", () => {
    expect(nbsp(formatMoney("1210.00"))).toBe("1210,00 €");
    expect(nbsp(formatMoney("1234567.89"))).toBe("1.234.567,89 €");
    // 17 cifras significativas: un float lo redondearía.
    expect(nbsp(formatMoney("12345678901234.57"))).toBe("12.345.678.901.234,57 €");
    expect(formatMoney(null)).toBe("");
    expect(formatMoney("")).toBe("");
  });

  it("fechas dd/mm/aaaa, sin desfase de zona horaria req('RNF-11')", () => {
    expect(formatDate("2026-11-25")).toBe("25/11/2026");
    expect(formatDate("2026-03-01")).toBe("01/03/2026");
    expect(formatDate(null)).toBe("");
    expect(formatDate("basura")).toBe("");
  });
});
