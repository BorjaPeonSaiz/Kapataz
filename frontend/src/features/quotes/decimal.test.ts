import { describe, expect, it } from "vitest";
import { isBlank, parseDecimal, toInput } from "./decimal";

describe("decimales de los formularios", () => {
  it("acepta coma y punto y normaliza a punto req('RF-PR-01')", () => {
    expect(parseDecimal("12,50")).toBe("12.50");
    expect(parseDecimal("12.5")).toBe("12.5");
    expect(parseDecimal(" 7 ")).toBe("7");
  });

  it("rechaza vacío, texto, negativos y separadores de más req('RF-PR-01')", () => {
    for (const bad of ["", "abc", "-5", "1,2,3", "1.", ".5", "1e3", "12,50 €"]) {
      expect(parseDecimal(bad)).toBeNull();
    }
  });

  it("isBlank ignora los espacios req('RF-PR-01')", () => {
    expect(isBlank("  ")).toBe(true);
    expect(isBlank("0")).toBe(false);
  });

  it("toInput quita ceros de más y respeta los decimales mínimos req('RNF-11')", () => {
    expect(toInput("3.0000")).toBe("3");
    expect(toInput("2.5000")).toBe("2,5");
    expect(toInput("45.00", 2)).toBe("45,00");
    expect(toInput("45.5", 2)).toBe("45,50");
    expect(toInput("45", 2)).toBe("45,00");
    expect(toInput(null)).toBe("");
  });
});
