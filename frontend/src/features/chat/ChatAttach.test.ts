import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { useDocumentsStore } from "@/stores/documents";
import ChatComposer from "./ChatComposer.vue";

let w: VueWrapper;
const IDLE = { phase: "idle", active: false, elapsed: 0, remaining: null, slow: false } as const;

async function open(wide: boolean, props: Record<string, unknown> = {}) {
  vi.stubGlobal("matchMedia", () => ({
    matches: wide,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  const pinia = createPinia();
  setActivePinia(pinia);
  const stub = { template: "<div />" };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: stub },
      { path: "/documentos", name: "documents", component: stub },
    ],
  });
  await router.push("/");
  w = mount(ChatComposer, {
    props: {
      modelValue: "",
      voice: IDLE,
      showMic: true,
      showAttach: true,
      placeholder: "",
      sending: false,
      stopping: false,
      blocked: false,
      ...props,
    },
    global: { plugins: [pinia, router] },
    attachTo: document.body,
  });
  await flushPromises();
  return router;
}
const attach = () => w.get('[data-testid="attach-button"]');

afterEach(() => {
  w.unmount();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("«Adjuntar» en el chat", () => {
  it("en el móvil abre la cámara y las fotos siguen en Documentos req('RF-IN-01')", async () => {
    const router = await open(false);
    const camera = w.get<HTMLInputElement>('[data-testid="photo-input"]');
    const click = vi.spyOn(camera.element, "click").mockImplementation(() => undefined);
    expect(camera.attributes("capture")).toBe("environment");
    await attach().trigger("click");
    expect(click).toHaveBeenCalledOnce();
    expect(router.currentRoute.value.name).toBe("chat");

    const photo = new File(["x"], "a.jpg", { type: "image/jpeg" });
    Object.defineProperty(camera.element, "files", { value: [photo], configurable: true });
    await camera.trigger("change");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("documents");
    expect(useDocumentsStore().takePhotos()).toEqual([photo]);
  });

  it("en el escritorio lleva a Documentos, sin enviar el mensaje req('RF-IN-01')", async () => {
    const router = await open(true);
    await attach().trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("documents");
    expect(w.emitted("submit")).toBeUndefined();
  });

  it("tiene nombre accesible y no se pulsa mientras se dicta req('RNF-10')", async () => {
    await open(true, { voice: { ...IDLE, phase: "recording", active: true } });
    expect(attach().attributes("aria-label")).toBe("Adjuntar un documento");
    expect(attach().attributes("disabled")).toBeDefined();
  });

  it("sin suscripción no está req('RN-12')", async () => {
    await open(true, { showAttach: false });
    expect(w.find('[data-testid="attach-button"]').exists()).toBe(false);
  });
});
