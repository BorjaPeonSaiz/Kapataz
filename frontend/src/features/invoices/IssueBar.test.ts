import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { h, nextTick, ref } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import IssueBar from "./IssueBar.vue";
import { INVOICE_ID, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
beforeEach(() => setActivePinia(createPinia()));
afterEach(() => wrapper?.unmount());

/** La barra con una acción de fase que aparece y desaparece, como en la factura final. */
function mountBar(withAction: boolean) {
  useSessionStore().user = testUser({ can_issue: false, demo_available: true });
  const action = ref(withAction);
  wrapper = mount(
    () =>
      h(
        IssueBar,
        { invoiceId: INVOICE_ID, phase: "idle", blocked: false },
        action.value ? { action: () => h("button", "Preparar rectificativa") } : {},
      ),
    { global: { plugins: [testRouter()] } },
  );
  return { w: wrapper, action };
}

describe("barra del borrador en la cuenta normal", () => {
  it("si la acción de la fase desaparece, sale el botón fiscal deshabilitado con su motivo req('RN-13')", async () => {
    const { w, action } = mountBar(true);
    expect(w.find("[data-testid=issue-disabled]").exists()).toBe(false);
    action.value = false;
    await nextTick();
    const button = w.get("[data-testid=issue-disabled]");
    expect(button.attributes("aria-disabled")).toBe("true");
    expect(w.find(`#${button.attributes("aria-describedby")}`).exists()).toBe(true);
  });

  it("si aparece la acción de la fase, el motivo de no emitir se quita req('RN-13')", async () => {
    const { w, action } = mountBar(false);
    const reason = w.get("[data-testid=issue-disabled]").attributes("aria-describedby");
    action.value = true;
    await nextTick();
    expect(w.text()).toContain("Preparar rectificativa");
    expect(w.find(`#${reason}`).exists()).toBe(false);
  });
});
