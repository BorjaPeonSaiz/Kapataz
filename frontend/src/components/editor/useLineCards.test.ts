import { afterEach, describe, expect, it } from "vitest";
import { useLineCards } from "./useLineCards";

afterEach(() => {
  document.body.innerHTML = "";
});

function cards() {
  document.body.innerHTML =
    '<div id="root"><button>Borrar</button><div data-field="title"><input /></div></div>';
  const editor = useLineCards({
    addLine: () => "1",
    removeLine: () => ({ next: null }),
    moveLine: () => undefined,
  });
  editor.root.value = document.querySelector<HTMLElement>("#root");
  return editor;
}

describe("foco en un campo", () => {
  it("lleva el foco al campo pedido req('RNF-10')", () => {
    cards().focusField("title");
    expect(document.activeElement).toBe(document.querySelector("input"));
  });

  it("un nombre de campo de la URL no se lee como selector req('RNF-10')", () => {
    const editor = cards();
    for (const field of ['"', "\\", "a\nb", 'x"], button, [y="']) {
      expect(() => editor.focusField(field)).not.toThrow();
      expect(document.activeElement).toBe(document.body);
    }
  });
});
