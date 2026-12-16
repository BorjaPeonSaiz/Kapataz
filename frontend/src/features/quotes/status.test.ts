import { describe, expect, it } from "vitest";
import {
  FILTER_STATUSES,
  isFilterKey,
  statusIcon,
  statusTone,
  versionDisplayState,
} from "./status";

describe("estado de un presupuesto en pantalla", () => {
  it("el borrador es el único con tono draft y lápiz req('RF-PR-04')", () => {
    expect(statusTone("draft")).toBe("draft");
    expect(statusIcon("draft")).toBe("pencil");
    expect(statusTone("sent")).toBe("neutral");
  });

  it("cada estado tiene su icono, nunca un candado req('RNF-10')", () => {
    const states = [
      "draft",
      "sent",
      "accepted",
      "rejected",
      "expired",
      "partially_invoiced",
      "invoiced",
      "superseded",
    ] as const;
    const icons = states.map(statusIcon);
    expect(new Set(icons).size).toBe(states.length);
    expect(icons).not.toContain("lock");
  });

  it("«Facturados» reúne facturado en parte y facturado req('RF-PR-04')", () => {
    expect(FILTER_STATUSES.invoiced).toEqual(["partially_invoiced", "invoiced"]);
    expect(FILTER_STATUSES.all).toEqual([]);
  });

  it("isFilterKey solo acepta los siete filtros req('RF-PR-01')", () => {
    expect(isFilterKey("sent")).toBe(true);
    expect(isFilterKey("todos")).toBe(false);
    expect(isFilterKey(undefined)).toBe(false);
  });

  it("una versión sustituida se ve «Sustituida» y la vigente lleva el estado del presupuesto req('RF-PR-04')", () => {
    const accepted = { status: "accepted", in_force_version: 2 } as const;
    expect(versionDisplayState(accepted, { state: "superseded", version: 1 })).toBe("superseded");
    expect(versionDisplayState(accepted, { state: "sent", version: 2 })).toBe("accepted");
  });

  it("con una versión nueva en borrador, la vigente sigue «Enviado» req('RF-PR-04')", () => {
    const revised = { status: "draft", in_force_version: 1 } as const;
    expect(versionDisplayState(revised, { state: "sent", version: 1 })).toBe("sent");
    expect(versionDisplayState(revised, { state: "draft", version: 2 })).toBe("draft");
  });
});
