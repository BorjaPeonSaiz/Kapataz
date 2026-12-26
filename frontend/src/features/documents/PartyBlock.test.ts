import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import type { CustomerCandidates } from "./api";
import PartyBlock from "./PartyBlock.vue";

const maria = {
  id: "c1111111-1111-4111-8111-111111111111",
  name: "María Ruiz",
  tax_id: "12345678Z",
  address: "Calle Mayor 1",
  lock_version: 0,
};

const mountBlock = (props: {
  candidates: CustomerCandidates | null;
  modelValue?: string;
  refreshed?: boolean;
  readonly?: boolean;
}) => mount(PartyBlock, { props: { party: "customer", ...props } });

describe("PartyBlock", () => {
  it("no pinta nada hasta tener candidatos req('RF-IN-08')", () => {
    expect(mountBlock({ candidates: null }).html()).toBe("<!--v-if-->");
  });

  it("un cliente con el mismo NIF se une solo y se dice req('RF-IN-08')", () => {
    const candidates: CustomerCandidates = { same_tax_id: maria, similar: [] };
    const w = mountBlock({ candidates });

    expect(w.text()).toContain("María Ruiz");
    expect(w.text()).toContain("12345678Z");
    expect(w.find('input[type="radio"]').exists()).toBe(false);
  });

  it("con parecidos, la persona elige y nunca se fusiona sin elegir req('RF-IN-08')", async () => {
    const candidates: CustomerCandidates = { same_tax_id: null, similar: [maria] };
    const w = mountBlock({ candidates, modelValue: "" });

    const radios = w.findAll('input[type="radio"]');
    expect(radios).toHaveLength(2);
    // Por defecto, cliente nuevo.
    expect((radios[1]!.element as HTMLInputElement).checked).toBe(true);
    expect(w.text()).toContain("Calle Mayor 1");

    await radios[0]!.setValue(true);
    expect(w.emitted("update:modelValue")).toEqual([[maria.id]]);
  });

  it("sin candidatos avisa de que se creará el cliente req('RF-IN-08')", () => {
    const w = mountBlock({ candidates: { same_tax_id: null, similar: [] } });

    expect(w.find('input[type="radio"]').exists()).toBe(false);
    expect(w.text()).not.toBe("");
  });

  it("avisa de que la lista se ha actualizado req('RF-IN-08')", () => {
    const w = mountBlock({
      candidates: { same_tax_id: null, similar: [maria] },
      refreshed: true,
    });

    expect(w.get('[role="status"]').text()).not.toBe("");
  });

  it("en solo lectura no se ofrece elegir req('RN-12')", () => {
    const w = mountBlock({ candidates: { same_tax_id: null, similar: [maria] }, readonly: true });

    expect(w.html()).toBe("<!--v-if-->");
  });
});
