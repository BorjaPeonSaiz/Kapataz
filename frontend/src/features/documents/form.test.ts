import { describe, expect, it } from "vitest";
import { fieldId, fromValues, locToPath, toValues } from "./form";
import { normalizeDecimal } from "@/lib/decimal";

describe("formulario de extracción", () => {
  it("normaliza importes con coma o punto a cadena decimal req('RF-IN-06')", () => {
    expect(normalizeDecimal("1.210,50")).toBe("1210.50");
    expect(normalizeDecimal("1210,5 €")).toBe("1210.5");
    expect(normalizeDecimal("1210.00")).toBe("1210.00");
    expect(normalizeDecimal("1.210.500")).toBe("1210500");
    // Tres cifras tras el punto son millares (R4-14); si no, es el punto decimal.
    expect(normalizeDecimal("1.210")).toBe("1210");
    expect(normalizeDecimal("1.5")).toBe("1.5");
    expect(normalizeDecimal("12.50")).toBe("12.50");
    expect(normalizeDecimal("1.21")).toBe("1.21");
    expect(normalizeDecimal("-1.210")).toBe("-1210");
    expect(normalizeDecimal("1.2345")).toBe("1.2345");
    expect(normalizeDecimal("21 %")).toBe("21");
    expect(normalizeDecimal("")).toBe("");
    // Lo que no es un número pasa tal cual: lo rechaza el servidor con 422.
    expect(normalizeDecimal("doce")).toBe("doce");
  });

  it("muestra los importes con coma y vuelven iguales al guardar req('RF-IN-06')", () => {
    const form = fromValues({ total: "1210.50", lines: [{ quantity: "1.210", amount: "100.00" }] });
    expect(form.total).toBe("1210,50");
    expect(form.lines[0]?.amount).toBe("100,00");
    const out = toValues(form);
    expect(out.total).toBe("1210.50");
    expect(form.lines[0]?.quantity).toBe("1,210");
    expect(out.lines?.[0]?.quantity).toBe("1.210");
    expect(out.lines?.[0]?.amount).toBe("100.00");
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
        item_reference: null,
      },
    ]);
    expect(out.total).toBe("121.00");
    expect(out.reverse_charge).toBe(false);
  });

  it("conserva la referencia y los cuatro decimales de un proveedor req('RF-IN-06')", () => {
    const [line] = toValues(
      fromValues({ lines: [{ unit_price: "0.1234", item_reference: "CAB-25" }] }),
    ).lines!;
    expect(line).toMatchObject({ unit_price: "0.1234", item_reference: "CAB-25" });
  });

  it("el asunto se envía recortado y vacío es null req('RF-IN-06')", () => {
    expect(toValues(fromValues({ subject: "  Reforma del baño " })).subject).toBe(
      "Reforma del baño",
    );
    expect(toValues(fromValues({ subject: "" })).subject).toBeNull();
    expect(toValues(fromValues({ subject: "   " })).subject).toBeNull();
    expect(toValues(fromValues({})).subject).toBeNull();
  });

  it("convierte la ubicación de un error 422 en la ruta del campo req('RF-IN-06')", () => {
    expect(locToPath(["body", "lines", 2, "amount"])).toBe("lines[2].amount");
    expect(locToPath(["body", "customer", "tax_id"])).toBe("customer.tax_id");
    expect(locToPath(["body", "total"])).toBe("total");
    expect(fieldId("lines[2].amount")).toBe("f-lines-2-amount");
  });
});
