import { describe, expect, it } from "vitest";
import type { ReviewReason } from "./api";
import { ackableCounts, reasonText, remainingCount, resolvePending } from "./reasons";

const known: ReviewReason[] = [
  {
    code: "total_no_cuadra",
    severity: "needs_acknowledgment",
    detail: "x",
    field: "total",
    printed: "1300.00",
    expected: "1210.00",
    difference: "90.00",
  },
];

describe("motivos de revisión", () => {
  it("un pendiente del 409 recupera sus importes del detalle por código y campo req('RF-IN-05')", () => {
    const r = resolvePending(
      { code: "total_no_cuadra", severity: "needs_acknowledgment", field: "total" },
      known,
    );
    expect(r.found).toBe(true);
    expect(r.reason.printed).toBe("1300.00");
  });

  it("si el detalle no lo tiene, queda sin cifras y se avisa req('RF-IN-05')", () => {
    const r = resolvePending(
      { code: "total_no_cuadra", severity: "blocking", field: "otro" },
      known,
    );
    expect(r.found).toBe(false);
    expect(r.reason.printed).toBeNull();
  });

  it("el texto formatea los importes en es-ES y un código desconocido usa el detalle req('RF-IN-05')", () => {
    const t = (k: string, p?: Record<string, unknown>) =>
      k === "documents.reason.total_no_cuadra"
        ? `pone ${String(p?.printed)} y son ${String(p?.expected)}`
        : k;
    const te = (k: string) => k === "documents.reason.total_no_cuadra";
    const text = reasonText(t, te, known[0]!).split(String.fromCharCode(160)).join(" ");
    expect(text).toBe("pone 1300,00 € y son 1210,00 €");
    expect(
      reasonText(t, te, { ...known[0]!, code: "nuevo" as never, detail: "Texto del servidor" }),
    ).toBe("Texto del servidor");
  });
});

describe("avisos aceptables por código", () => {
  const dos: ReviewReason[] = [
    { ...known[0]!, code: "linea_no_cuadra", field: "lines[0].amount" },
    { ...known[0]!, code: "linea_no_cuadra", field: "lines[1].amount" },
    { ...known[0]!, code: "falta_dato", severity: "blocking", field: "number" },
    { ...known[0]!, code: "confianza_baja", severity: "informative", field: "total" },
  ];

  it("cuenta los avisos aceptables de cada código req('RF-IN-05')", () => {
    expect([...ackableCounts(dos)]).toEqual([["linea_no_cuadra", 2]]);
  });

  it("aceptar un código resuelve todos sus avisos, como hace el servidor req('RF-IN-05')", () => {
    expect(remainingCount(dos, new Set())).toBe(3);
    expect(remainingCount(dos, new Set(["linea_no_cuadra"]))).toBe(1);
  });
});
