import { describe, expect, it } from "vitest";
import { fieldId, fromValues, locToPath, normalizeDecimal, toValues } from "./form";

describe("formulario de extracción", () => {
  it("normaliza importes con coma o punto a cadena decimal req('RF-IN-06')", () => {
    expect(normalizeDecimal("1.210,50")).toBe("1210.50");
    expect(normalizeDecimal("1210,5 €")).toBe("1210.5");
    expect(normalizeDecimal("1210.00")).toBe("1210.00");
    expect(normalizeDecimal("1.210.500")).toBe("1210500");
    expect(normalizeDecimal("21 %")).toBe("21");
    expect(normalizeDecimal("")).toBe("");
    // Lo que no es un número pasa tal cual: lo rechaza el servidor con 422.
    expect(normalizeDecimal("doce")).toBe("doce");
  });

  it("ida y vuelta: lo vacío es null y no se inventa nada req('RF-IN-06')", () => {
    const values = {
      number: "F-1",
      customer: { name: "Ana", tax_id: null },
      lines: [{ concept: "Mano de obra", amount: "100.00" }],
      total: "121.00",
    };
    const out = toValues(fromValues(values));
    expect(out.number).toBe("F-1");
    expect(out.issue_date).toBeNull();
    expect(out.customer).toEqual({ name: "Ana", tax_id: null, address: null });
    expect(out.lines).toEqual([
      {
        concept: "Mano de obra",
        quantity: null,
        unit: null,
        unit_price: null,
        discount: null,
        amount: "100.00",
        vat_rate: null,
      },
    ]);
    expect(out.total).toBe("121.00");
    expect(out.reverse_charge).toBe(false);
  });

  it("convierte la ubicación de un error 422 en la ruta del campo req('RF-IN-06')", () => {
    expect(locToPath(["body", "lines", 2, "amount"])).toBe("lines[2].amount");
    expect(locToPath(["body", "customer", "tax_id"])).toBe("customer.tax_id");
    expect(locToPath(["body", "total"])).toBe("total");
    expect(fieldId("lines[2].amount")).toBe("f-lines-2-amount");
  });
});
