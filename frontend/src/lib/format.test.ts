import { describe, expect, it } from "vitest";
import {
  formatDate,
  formatDateLong,
  formatDateMedium,
  formatDateRange,
  formatDayMonthLong,
  formatMoney,
  formatNumber,
  formatQuantity,
  formatTime,
  writtenDay,
} from "./format";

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

describe("fechas del chat", () => {
  it("fecha con mes abreviado, rango sin repetir el año y fecha larga req('RF-CO-07')", () => {
    expect(formatDateMedium("2026-03-31")).toBe("31 mar 2026");
    expect(formatDateMedium("")).toBe("");
    expect(formatDateRange("2026-01-01", "2026-03-31")).toBe("1 ene – 31 mar 2026");
    expect(formatDateRange("2025-11-15", "2026-03-31")).toBe("15 nov 2025 – 31 mar 2026");
    expect(formatDateRange("basura", "2026-03-31")).toBe("");
    expect(formatDateLong("2027-01-01T12:00:00Z")).toBe("1 de enero de 2027");
    expect(formatDateLong(null)).toBe("");
  });
});

describe("formatNumber, formatQuantity y formatTime", () => {
  it("formatNumber da dos decimales y coma, sin moneda req('RNF-11')", () => {
    expect(formatNumber("38.5")).toBe("38,50");
    expect(formatNumber(null)).toBe("");
  });

  it("formatQuantity quita los ceros de más req('RNF-11')", () => {
    expect(formatQuantity("3.0000")).toBe("3");
    expect(formatQuantity("2.5")).toBe("2,5");
    expect(formatQuantity("")).toBe("");
  });

  it("formatTime da hora y minutos y tolera lo vacío req('RNF-11')", () => {
    expect(formatTime(new Date(2026, 11, 10, 18, 42))).toBe("18:42");
    expect(formatTime("no es una fecha")).toBe("");
    expect(formatTime(null)).toBe("");
  });
});

describe("día de la renovación de la IA", () => {
  it("es el que escribe el servidor, sea cual sea la hora del dispositivo req('RF-UC-01')", () => {
    // Las 00:00 en Madrid son las 23:00 del día anterior en Canarias.
    expect(formatDayMonthLong(writtenDay("2027-01-01T00:00:00+01:00"))).toBe("1 de enero");
    expect(formatDateLong(writtenDay("2027-01-01T00:00:00+13:00"))).toBe("1 de enero de 2027");
    expect(formatDayMonthLong(writtenDay(null))).toBe("");
  });
});
