import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { hasUnsavedWork, useTypedWork } from "./unsavedWork";

describe("Lo que se perdería al recargar", () => {
  it("un alta cuenta desde que se escribe hasta que se sale req('RF-MO-04')", async () => {
    const Form = { setup: () => void useTypedWork(), template: "<input />" };
    const w = mount(Form, { attachTo: document.body });
    expect(hasUnsavedWork()).toBe(false);
    await w.get("input").setValue("Baño de Tiburcio");
    expect(hasUnsavedWork()).toBe(true);
    w.unmount();
    expect(hasUnsavedWork()).toBe(false);
  });
});
