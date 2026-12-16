import { describe, expect, it } from "vitest";
import {
  decimalProblem,
  isBlank,
  MONEY,
  parseDecimal,
  PERCENT,
  QUANTITY,
  toInput,
} from "./decimal";

describe("decimales de los formularios", () => {
  it("acepta coma y punto y normaliza a punto req('RF-PR-01')", () => {
    expect(parseDecimal("12,50", MONEY)).toBe("12.50");
    expect(parseDecimal("12.5", MONEY)).toBe("12.5");
    expect(parseDecimal(" 7 ", MONEY)).toBe("7");
    expect(parseDecimal("12,50 €", MONEY)).toBe("12.50");
    expect(parseDecimal("10 %", PERCENT)).toBe("10");
    expect(parseDecimal("007", MONEY)).toBe("7");
  });

  it("los puntos de millar valen lo mismo en todas las pantallas req('RF-PR-01')", () => {
    expect(parseDecimal("1.500", QUANTITY)).toBe("1500");
    expect(parseDecimal("1.234,50", MONEY)).toBe("1234.50");
    expect(parseDecimal("1,5", QUANTITY)).toBe("1.5");
    expect(parseDecimal("0.125", QUANTITY)).toBe("0.125");
  });

  it("rechaza lo que el servidor no admite, y dice por qué req('RF-PR-01')", () => {
    expect(decimalProblem("12,345", MONEY)).toBe("decimals2");
    expect(decimalProblem("12,345", QUANTITY)).toBeNull();
    expect(decimalProblem("1,2345", QUANTITY)).toBe("decimals3");
    expect(decimalProblem("12345678", MONEY)).toBeNull();
    expect(decimalProblem("123456789", MONEY)).toBe("tooBig");
    expect(decimalProblem("doce", MONEY)).toBe("number");
    expect(parseDecimal("12,345", MONEY)).toBeNull();
  });

  it("rechaza vacío, texto, negativos y separadores de más req('RF-PR-01')", () => {
    for (const bad of ["", "abc", "-5", "1,2,3", "1.", ".5", "1e3"]) {
      expect(parseDecimal(bad, MONEY)).toBeNull();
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
