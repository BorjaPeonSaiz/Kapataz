import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const tokens = readFileSync(resolve(process.cwd(), "src/styles/tokens.css"), "utf8");

const components = import.meta.glob("../**/*.vue", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("tokens de diseño", () => {
  it("la paleta lleva los hexadecimales exactos de la tabla, en claro y oscuro req('RNF-10')", () => {
    for (const hex of [
      "#FFF7ED",
      "#B04E24",
      "#D66C3A",
      "#3A2E28",
      "#1A1512",
      "#F0956A",
      "#8C7A6E",
    ]) {
      expect(tokens).toContain(hex);
    }
    expect(tokens).toContain(':root[data-theme="dark"]');
    expect(tokens).toContain("prefers-color-scheme: dark");
  });

  // Los contrastes de RNF-10 se calculan sobre los tokens: un hexadecimal suelto se los salta.
  it("los componentes no llevan hexadecimales sueltos req('RNF-10')", () => {
    const hex = /#[0-9a-fA-F]{3,8}\b/;
    const offenders = Object.entries(components)
      .filter(([, src]) => hex.test(src.replace(/href="#[\w-]+"/g, "")))
      .map(([file]) => file);
    expect(offenders).toEqual([]);
  });
});

/** Las variables de un bloque de tokens.css, por su selector. */
function block(selector: string): Record<string, string> {
  const start = tokens.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`No está el bloque ${selector}`);
  const body = tokens.slice(start, tokens.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2]]));
}

/** Contraste WCAG 2.x entre dos hexadecimales. */
function contrast(a: string, b: string): number {
  const luminance = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * bl!;
  };
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light! + 0.05) / (dark! + 0.05);
}

// La tabla de docs/02 manda: cada pareja, con su mínimo y las cifras que publica.
const doc = readFileSync(resolve(process.cwd(), "../docs/02-arquitectura.md"), "utf8");
const table = doc.slice(doc.indexOf("**Contrastes calculados**"));
const number = (text: string) => Number(text.replace(",", "."));
const pairs = [
  ...table.matchAll(
    /^\| `([\w-]+)` \/ `([\w-]+)`[^|]*\| ([\d,]+) \| ([\d,]+) \| ([\d,]+) \|\r?$/gm,
  ),
].map((m) => ({
  name: `${m[1]} / ${m[2]}`,
  fg: `color-${m[1]}`,
  bg: `color-${m[2]}`,
  light: number(m[3]!),
  dark: number(m[4]!),
  min: number(m[5]!),
}));

describe("contrastes (RNF-10, WCAG 2.2 AA)", () => {
  const light = block(":root");
  const dark = block(':root[data-theme="dark"]');

  it("se leen todas las parejas de la tabla de docs/02 req('RNF-10')", () => {
    expect(pairs).toHaveLength(28);
    for (const p of pairs) expect([3, 4.5]).toContain(p.min);
  });

  it.each(pairs)("$name llega a $min en claro y en oscuro req('RNF-10')", (p) => {
    for (const [theme, published] of [
      [light, p.light],
      [dark, p.dark],
    ] as const) {
      const ratio = contrast(theme[p.fg]!, theme[p.bg]!);
      expect(ratio).toBeGreaterThanOrEqual(p.min);
      expect(Math.abs(ratio - published)).toBeLessThan(0.011);
    }
  });

  it("el oscuro del sistema y el elegido en Ajustes son el mismo req('RNF-10')", () => {
    expect(block(':root:not([data-theme="light"])')).toEqual(dark);
  });
});
