import { describe, expect, it } from "vitest";
import {
  draftBody,
  emptyLine,
  formErrors,
  formFromVersion,
  isBlankNewLine,
  lineErrors,
  validityError,
} from "./draftForm";
import { line, version } from "./testing";

describe("formulario del borrador", () => {
  it("convierte la versión del servidor en texto de campos req('RF-PR-01')", () => {
    const f = formFromVersion(
      version({ lines: [line({ quantity: "3.0000", unit_price: "45.00" })] }),
    );

    expect(f.lines[0]).toMatchObject({ quantity: "3", unitPrice: "45,00", unit: "ud" });
    expect(f.validityDays).toBe("30");
    expect(f.recipientType).toBeNull();
  });

  it("una línea nueva sin nada escrito no se guarda ni se valida req('RF-PR-01')", () => {
    const f = formFromVersion(version({ lines: [] }));
    f.lines.push(emptyLine());

    expect(isBlankNewLine(f.lines[0]!)).toBe(true);
    expect(formErrors(f).size).toBe(0);
    expect(draftBody(f).body.lines).toEqual([]);
  });

  it("cantidad: coma o punto, mayor que 0 req('RF-PR-01')", () => {
    const l = emptyLine();
    l.description = "x";
    for (const [value, code] of [
      ["0", "quantity"],
      ["-2", "quantity"],
      ["", "quantity"],
      ["abc", "number"],
    ] as const) {
      l.quantity = value;
      expect(lineErrors(l).quantity).toBe(code);
    }
    l.quantity = "2,5";
    expect(lineErrors(l).quantity).toBeUndefined();
  });

  it("precio: vacío vale (sin precio), negativo y texto no req('RF-PR-01')", () => {
    const l = emptyLine();
    l.description = "x";
    expect(lineErrors(l).unitPrice).toBeUndefined();
    l.unitPrice = "-1";
    expect(lineErrors(l).unitPrice).toBe("price");
    l.unitPrice = "doce";
    expect(lineErrors(l).unitPrice).toBe("number");
    l.unitPrice = "0";
    expect(lineErrors(l).unitPrice).toBeUndefined();
  });

  it("descuento: de 0 a 100 req('RF-PR-01')", () => {
    const l = emptyLine();
    l.description = "x";
    l.discount = "101";
    expect(lineErrors(l).discount).toBe("discount");
    l.discount = "100";
    expect(lineErrors(l).discount).toBeUndefined();
    l.discount = "-5";
    expect(lineErrors(l).discount).toBe("discount");
    l.discount = "10%";
    expect(lineErrors(l).discount).toBeUndefined();
    l.discount = "diez";
    expect(lineErrors(l).discount).toBe("number");
    l.discount = "1000";
    expect(lineErrors(l).discount).toBe("discount");
  });

  it("un precio con más de 2 decimales se señala en su campo, no bloquea el guardado con un 422 req('RF-PR-01')", () => {
    const l = { ...emptyLine(), description: "Tubo", quantity: "1,125", unitPrice: "12,345" };
    expect(lineErrors(l)).toEqual({ unitPrice: "decimals2" });
  });

  it("el concepto es obligatorio en una línea con algo escrito req('RF-PR-01')", () => {
    const l = emptyLine();
    l.unitPrice = "10";

    expect(lineErrors(l).description).toBe("concept");
  });

  it("la validez va de 1 a 365 días req('RF-PR-02')", () => {
    const f = formFromVersion(version());
    for (const [days, bad] of [
      ["0", true],
      ["366", true],
      ["abc", true],
      ["", true],
      ["1", false],
      ["365", false],
    ] as const) {
      f.validityDays = days;
      expect(validityError(f)).toBe(bad);
    }
  });

  it("el cuerpo lleva el id de las líneas que ya existen y el concepto solo en las nuevas req('RF-PR-01')", () => {
    const f = formFromVersion(version());
    const nueva = emptyLine();
    nueva.description = "Enchufe";
    nueva.unitPrice = "12,5";
    nueva.catalogItemId = "k-1";
    f.lines.push(nueva);
    f.recipientType = "business";
    f.dwelling = true;
    f.subject = "  ";

    const { body, keys } = draftBody(f);

    expect(keys).toHaveLength(2);
    expect(body.lines?.[0]?.id).toBe(line().id);
    expect(body.lines?.[0]).not.toHaveProperty("catalog_item_id");
    expect(body.lines?.[1]).toMatchObject({
      description: "Enchufe",
      unit_price: "12.5",
      catalog_item_id: "k-1",
    });
    expect(body.lines?.[1]).not.toHaveProperty("id");
    // Con «Empresa» la vivienda no es un dato, y un asunto en blanco va como null.
    expect(body.dwelling_over_two_years).toBeNull();
    expect(body.subject).toBeNull();
    expect(body.validity_days).toBe(30);
  });
});
