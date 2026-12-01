import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { createAppI18n } from "@/i18n";
import { PROBLEM, problemMessageKey } from "./problem";

describe("problemMessageKey", () => {
  const i18n = createAppI18n();

  it("cada tipo de error del contrato tiene mensaje en es-ES req('RNF-11')", () => {
    for (const type of Object.values(PROBLEM)) {
      const key = problemMessageKey({ type });
      expect(key).not.toBe("errors.problem.unknown");
      expect(i18n.global.te(key)).toBe(true);
    }
  });

  it("cubre todos los slugs que el backend puede devolver en api/errors.py req('RNF-11')", () => {
    const source = readFileSync(
      resolve(process.cwd(), "../backend/src/kapataz/api/errors.py"),
      "utf8",
    );
    // Todo literal con forma de slug: claves de _DOMAIN_PROBLEMS, valores de _SQLSTATE_PROBLEMS
    // y _HTTP_PROBLEMS, y las constantes sueltas.
    const slugs = new Set(
      [...source.matchAll(/"([a-z]+(?:-[a-z]+)+|prohibido)"/g)].map((m) => m[1]),
    );
    expect(slugs.size).toBeGreaterThan(20);
    const known = new Set<string>(Object.values(PROBLEM));
    const missing = [...slugs].filter((s) => !known.has(`/problemas/${s}`) && s !== "error-http");
    expect(missing).toEqual([]);
  });

  it("un tipo desconocido o sin tipo usa el mensaje genérico req('RNF-11')", () => {
    expect(problemMessageKey({ type: "/problemas/otro" })).toBe("errors.problem.unknown");
    expect(problemMessageKey(undefined)).toBe("errors.problem.unknown");
    expect(i18n.global.te("errors.problem.unknown")).toBe(true);
  });
});
