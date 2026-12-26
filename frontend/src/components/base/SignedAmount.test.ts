import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import InvoiceTotals from "@/features/invoices/InvoiceTotals.vue";
import SignedAmount from "./SignedAmount.vue";
import { invoiceTotals } from "@/features/invoices/testing";

const spaced = (s: string) => s.replace(/\s/g, " ");
const parts = (value: string | null, subtract = false) => {
  const w = mount(SignedAmount, { props: { value, subtract } });
  const hidden = w.find("[aria-hidden=true]");
  return {
    read: spaced(w.find(".sr-only").exists() ? w.get(".sr-only").text() : w.text()),
    shown: spaced(hidden.exists() ? hidden.text() : w.text()),
  };
};

describe("un importe con signo", () => {
  it("R8-F-06: negativo, se lee «menos» separado del importe y se pinta con el signo menos req('RNF-05')", () => {
    expect(parts("-45.00")).toEqual({ read: "menos 45,00 €", shown: "−45,00 €" });
    expect(parts("45.00")).toEqual({ read: "45,00 €", shown: "45,00 €" });
    expect(parts("0.00")).toEqual({ read: "0,00 €", shown: "0,00 €" });
  });

  it("R8-F-04: lo que se resta lleva «menos»; si llega negativo, se suma req('RF-FA-05') req('RF-FA-15')", () => {
    expect(parts("15.00", true)).toEqual({ read: "menos 15,00 €", shown: "−15,00 €" });
    expect(parts("-15.00", true)).toEqual({ read: "15,00 €", shown: "15,00 €" });
    expect(parts("0.00", true)).toEqual({ read: "0,00 €", shown: "0,00 €" });
  });
});

describe("totales de una rectificativa por diferencias", () => {
  it("R8-F-04: la retención y la garantía negativas salen, con «A pagar», y sin guiones req('RF-FA-04') req('RF-FA-05') req('RF-FA-15')", () => {
    const w = mount(InvoiceTotals, {
      props: {
        invoice: {
          totals: invoiceTotals({
            base: "-100.00",
            breakdown: [{ rate: "21", base: "-100.00", amount: "-21.00" }],
            tax: "-21.00",
            total: "-121.00",
            withholding: "-15.00",
            guarantee: "-5.00",
            amount_due: "-101.00",
          }),
          warnings: [],
          pending_excess: null,
          final: null,
          guarantee: { rate_pct: "5", due_date: "2027-12-01" },
          withholding_pct: "15",
        },
      },
    });
    const text = (id: string) => spaced(w.get(`[data-testid=${id}]`).text());
    expect(text("withholding")).toBe("15,00 €");
    expect(text("guarantee")).toBe("5,00 €");
    expect(spaced(w.get("[data-testid=amount-due] .sr-only").text())).toBe("menos 101,00 €");
    expect(spaced(w.get("[data-testid=base] .sr-only").text())).toBe("menos 100,00 €");
    expect(w.text()).not.toMatch(/-\d/);
  });
});
