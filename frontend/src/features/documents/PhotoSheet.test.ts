import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { aiNoticeStale } from "@/api/aiNotice";
import { PROBLEM } from "@/api/problem";
import { useSessionStore } from "@/stores/session";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { PENDING_NOTICE, testUser } from "@/test/user";

const api = vi.hoisted(() => ({ uploadPhotos: vi.fn(), getPhotoNotice: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const shrink = vi.hoisted(() => vi.fn());
vi.mock("./photos", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./photos")>()),
  shrinkPhoto: shrink,
}));

import PhotoSheet from "./PhotoSheet.vue";
import { summary } from "./testing";

const photo = (name: string, type = "image/jpeg") => new File([name], name, { type });
const DONE = {
  items: [
    { outcome: "imported", filename: "Foto del 26-12-2026, 2 hojas", document: summary("F") },
  ],
};
let wrapper: VueWrapper;

async function open(photos: File[]) {
  wrapper = mount(PhotoSheet, { props: { photos }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}
async function pick(files: File[]) {
  const input = wrapper.get('[data-testid="photo-input"]');
  Object.defineProperty(input.element, "files", { value: files, configurable: true });
  await input.trigger("change");
  await flushPromises();
}
async function press(label: string) {
  const button = wrapper
    .findAll("button")
    .find((b) => b.text() === label || b.attributes("aria-label") === label);
  if (!button) throw new Error(`No hay botón «${label}»`);
  await button.trigger("click");
  await flushPromises();
}
/** Nombre de las fotos en el orden en que se subieron. */
const sent = (call = 0) => (api.uploadPhotos.mock.calls[call]![0] as File[]).map((f) => f.name);
const title = () => wrapper.get('[role="dialog"] h2').text();

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  let n = 0;
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:${n++}`);
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  shrink.mockImplementation((f: File) => Promise.resolve(f));
  api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: false } });
  api.uploadPhotos.mockResolvedValue({ ok: true, data: DONE });
});
afterEach(() => {
  wrapper.unmount();
  vi.restoreAllMocks();
});

describe("PhotoSheet", () => {
  it("junta las hojas, las ordena con botones y las sube en una petición req('RF-IN-01')", async () => {
    await open([photo("a")]);
    expect(title()).toBe("Fotos de este documento (1 de 5)");
    await pick([photo("b")]);
    expect(wrapper.findAll("img").map((i) => i.attributes("alt"))).toEqual([
      "Hoja 1 de 2",
      "Hoja 2 de 2",
    ]);

    await press("Mover la hoja 2 antes");
    expect(wrapper.get('[aria-live="polite"]').text()).toBe("Hoja 2 movida a la posición 1");
    // El foco sigue en el botón de la hoja movida.
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Mover la hoja 1 antes");

    await press("Subir documento");
    expect(api.uploadPhotos).toHaveBeenCalledTimes(1);
    expect(sent()).toEqual(["b", "a"]);
    expect(wrapper.emitted("uploaded")).toEqual([[DONE]]);
  });

  it("con cinco hojas no deja añadir más y dice cuáles se han quedado fuera req('RF-IN-01')", async () => {
    await open(["a", "b", "c", "d"].map((n) => photo(n)));
    await pick([photo("e"), photo("f")]);

    expect(wrapper.findAll("img")).toHaveLength(5);
    expect(wrapper.find('[data-testid="add-photo"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("Como mucho 5 hojas por documento.");
    expect(wrapper.get('[role="alert"]').text()).toContain("Las demás no se han añadido");
  });

  it("una foto que no se abre, o que no es una foto, no se añade req('RF-IN-01')", async () => {
    await open([photo("a")]);
    shrink.mockResolvedValueOnce(null);
    await pick([photo("rota")]);
    expect(wrapper.findAll("img")).toHaveLength(1);
    expect(wrapper.get('[role="alert"]').text()).toBe(
      "No se ha podido abrir esta foto. Hazla otra vez.",
    );
    await pick([photo("c.heic", "image/heic")]);
    expect(wrapper.findAll("img")).toHaveLength(1);
    expect(wrapper.get('[role="alert"]').text()).toBe("Solo se admiten fotos en JPEG o PNG.");
  });

  it("mientras prepara una foto enseña su hueco y no deja subir req('RF-IN-01')", async () => {
    let ready!: (f: File) => void;
    shrink.mockReturnValueOnce(new Promise((r) => (ready = r)));
    await open([photo("a")]);
    expect(wrapper.find('[data-testid="photo-skeleton"]').exists()).toBe(true);
    await press("Subir documento");
    expect(api.uploadPhotos).not.toHaveBeenCalled();

    ready(photo("a"));
    await flushPromises();
    await press("Subir documento");
    expect(sent()).toEqual(["a"]);
  });

  it("quitar una foto la suelta de la memoria y el foco pasa a la siguiente req('RNF-10')", async () => {
    await open([photo("a"), photo("b")]);
    await press("Quitar la hoja 1");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:0");
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Quitar la hoja 1");
    await press("Quitar la hoja 1");
    expect((document.activeElement as HTMLElement).dataset.testid).toBe("add-photo");
    await press("Subir documento");
    expect(api.uploadPhotos).not.toHaveBeenCalled();
  });

  it("con pantalla táctil pide las fotos de una en una, para que se abra la cámara req('RF-IN-01')", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(pointer: coarse)",
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    await open([photo("a")]);
    const input = wrapper.get<HTMLInputElement>('[data-testid="photo-input"]').element;
    expect(input.multiple).toBe(false);
    expect(input.getAttribute("capture")).toBe("environment");
    vi.unstubAllGlobals();
  });

  it("cancelar con fotos hechas pide confirmación req('RF-IN-01')", async () => {
    await open([photo("a"), photo("b")]);
    await press("Cancelar");
    expect(title()).toBe("¿Descartar 2 fotos?");
    await press("Seguir con ellas");
    expect(wrapper.findAll("img")).toHaveLength(2);
    expect(wrapper.emitted("close")).toBeUndefined();

    await press("Cancelar");
    await press("Descartar");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("al cerrarse suelta todas las miniaturas req('RF-IN-10')", async () => {
    await open([photo("a"), photo("b")]);
    wrapper.unmount();
    expect(vi.mocked(URL.revokeObjectURL).mock.calls.flat()).toEqual(["blob:0", "blob:1"]);
  });

  describe("aviso del papel", () => {
    it("con la primera foto de la cuenta sale antes de subirla, una vez req('RF-IN-10')", async () => {
      api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: true } });
      api.uploadPhotos.mockResolvedValueOnce({ ok: false, status: 500 });
      await open([photo("a")]);
      await press("Subir documento");
      expect(title()).toBe("Guarda el papel: esta copia no lo sustituye");
      expect(api.uploadPhotos).not.toHaveBeenCalled();

      await press("Entendido");
      expect(api.uploadPhotos).toHaveBeenCalledTimes(1);
      // El reintento ya no lo repite.
      await press("Subir documento");
      expect(api.uploadPhotos).toHaveBeenCalledTimes(2);
      expect(wrapper.emitted("uploaded")).toHaveLength(1);
    });

    it("«Volver a las fotos» no sube nada req('RF-IN-10')", async () => {
      api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: true } });
      await open([photo("a")]);
      await press("Subir documento");
      await press("Volver a las fotos");
      expect(wrapper.findAll("img")).toHaveLength(1);
      expect(api.uploadPhotos).not.toHaveBeenCalled();
    });

    it("si no se puede saber si ya salió, sale req('RF-IN-10')", async () => {
      api.getPhotoNotice.mockRejectedValue(new TypeError("fetch failed"));
      await open([photo("a")]);
      await press("Subir documento");
      expect(title()).toBe("Guarda el papel: esta copia no lo sustituye");
    });
  });

  it("sin conexión la hoja no se cierra y conserva las fotos req('RF-IN-01')", async () => {
    api.uploadPhotos.mockRejectedValueOnce(new TypeError("fetch failed"));
    await open([photo("a")]);
    await press("Subir documento");
    expect(wrapper.get('[role="alert"]').text()).toBe(
      "Sin conexión. Las fotos siguen aquí: súbelas cuando vuelva.",
    );
    expect(wrapper.findAll("img")).toHaveLength(1);
    await press("Subir documento");
    expect(wrapper.emitted("uploaded")).toHaveLength(1);
  });

  it.each([
    [415, PROBLEM.photoNotAllowed, "photoNotAllowed"],
    [413, PROBLEM.photoTooLarge, "photoTooLarge"],
    [413, PROBLEM.tooLarge, "photoTooLarge"],
    [422, PROBLEM.tooManyPhotos, "tooManyPhotos"],
  ])("un %i %s va al resultado de la subida req('RF-IN-01')", async (status, type, reason) => {
    api.uploadPhotos.mockResolvedValue({ ok: false, status, type });
    await open([photo("a")]);
    await press("Subir documento");
    expect(wrapper.emitted("rejected")).toEqual([[reason]]);
  });

  it("sin suscripción pasa a solo lectura req('RN-12')", async () => {
    api.uploadPhotos.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });
    await open([photo("a")]);
    await press("Subir documento");
    expect(wrapper.emitted("readOnly")).toHaveLength(1);
  });
});

describe("PhotoSheet: que las fotos no se pierdan ni cambien de manos", () => {
  it("con la quinta hoja el foco no se sale del diálogo req('RNF-10')", async () => {
    await open(["a", "b", "c", "d"].map((n) => photo(n)));
    wrapper.get<HTMLElement>('[data-testid="add-photo"]').element.focus();
    await pick([photo("e")]);
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Quitar la hoja 5");
  });

  it("«atrás» con fotos hechas pregunta antes de perderlas req('RF-IN-01')", async () => {
    useSessionStore().user = testUser();
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: "/documentos",
          component: { components: { PhotoSheet }, template: '<PhotoSheet :photos="p" />', data },
        },
        { path: "/", component: { template: "<div />" } },
      ],
    });
    function data() {
      return { p: [photo("a")] };
    }
    await router.push("/documentos");
    wrapper = mount(
      { components: { RouterView }, template: "<RouterView />" },
      { global: { plugins: [router] }, attachTo: document.body },
    );
    await flushPromises();
    void router.push("/");
    await flushPromises();
    expect(title()).toBe("¿Descartar 1 foto?");
    await press("Seguir con ellas");
    expect(router.currentRoute.value.path).toBe("/documentos");
    expect(wrapper.findAll("img")).toHaveLength(1);

    void router.push("/");
    await flushPromises();
    // Mientras se suben, no se sale: si falla, las fotos solo están aquí.
    await press("Seguir con ellas");
    let fail!: (reason: unknown) => void;
    api.uploadPhotos.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
    await press("Subir documento");
    await router.push("/");
    expect(router.currentRoute.value.path).toBe("/documentos");
    fail(new TypeError("fetch failed"));
    await flushPromises();
    expect(wrapper.findAll("img")).toHaveLength(1);

    void router.push("/");
    await flushPromises();
    await press("Descartar");
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("si durante la espera entra otra cuenta, no se suben a ella req('RN-10')", async () => {
    vi.useFakeTimers();
    try {
      const session = useSessionStore();
      session.user = testUser({ user_id: "ana" });
      api.uploadPhotos.mockResolvedValue({
        ok: false,
        status: 429,
        type: PROBLEM.tooManyRequests,
        retryAfter: 1,
      });
      await open([photo("a")]);
      await press("Subir documento");
      expect(api.uploadPhotos).toHaveBeenCalledTimes(1);
      session.user = testUser({ user_id: "berta" });
      await vi.advanceTimersByTimeAsync(5_000);
      expect(api.uploadPhotos).toHaveBeenCalledTimes(1);
      expect(wrapper.emitted("uploaded")).toBeUndefined();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("PhotoSheet y el aviso de IA (docs/11 §4.1)", () => {
  it("al subir deja su sitio al aviso; si se rechaza, las fotos siguen ahí req('RNF-01') req('RNF-10')", async () => {
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    const notice = useAiNoticeStore();
    await open([photo("a"), photo("b")]);
    await wrapper.get('[data-testid="sheet-confirm"]').trigger("click");
    await flushPromises();
    expect(notice.asking).toBe(true);
    // Un solo diálogo a la vez.
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false);
    await notice.decline();
    await flushPromises();
    expect(api.uploadPhotos).not.toHaveBeenCalled();
    expect(title()).toBe("Fotos de este documento (2 de 5)");
    expect(wrapper.get('[data-testid="sheet-confirm"]').attributes("aria-busy")).not.toBe("true");
  });

  it("R10-15: si el aviso ha cambiado, la hoja espera debajo y al cerrarlo vuelve con sus fotos req('RNF-01') req('RNF-10')", async () => {
    useSessionStore().user = testUser();
    api.uploadPhotos.mockImplementation(() => {
      aiNoticeStale.value = true;
      return Promise.resolve({ ok: false, status: 403, type: PROBLEM.aiNoticePending });
    });
    await open([photo("a")]);
    await wrapper.get('[data-testid="sheet-confirm"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false);
    aiNoticeStale.value = false;
    await flushPromises();
    expect(title()).toBe("Fotos de este documento (1 de 5)");
  });
});
