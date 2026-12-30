import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, type Router } from "vue-router";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

const getOverdue = vi.hoisted(() => vi.fn());
vi.mock("@/features/invoices/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/invoices/api")>()),
  getOverdue,
}));

// Lo que se carga al pulsar «Dictar»: se sustituye para no grabar ni convertir de verdad.
const engine = vi.hoisted(() => ({
  startRecording: vi.fn(),
  toWav: vi.fn(),
  uploadAudio: vi.fn(),
  fetchTranscription: vi.fn(),
  cancelTranscription: vi.fn(),
}));
vi.mock("./voice/engine", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./voice/engine")>()),
  ...engine,
}));

import { useChatStore } from "@/stores/chat";
import { hasUnsavedWork } from "@/lib/unsavedWork";
import { useSessionStore } from "@/stores/session";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { PENDING_NOTICE, testUser } from "@/test/user";
import ChatView from "./ChatView.vue";
import { MicrophoneError } from "./voice/recorder";
import type { TranscriptionOut, VoiceFailure } from "./voice/transcription";
import { installFakeMicrophone } from "./voice/testing";
import { PERIOD_END } from "./testing";

const ID = "f0f0f0f0-f0f0-4f0f-8f0f-f0f0f0f0f0f0";
const WAV = new Blob([new Uint8Array(44)], { type: "audio/wav" });
let wrapper: VueWrapper | null = null;
let router: Router;

async function mountChat() {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser();
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: ChatView },
      { path: "/conversaciones", name: "conversations", component: { template: "<div />" } },
      { path: "/documentos", name: "documents", component: { template: "<div />" } },
      { path: "/acceso", name: "login", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  wrapper = mount(ChatView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return wrapper;
}

const mic = (w: VueWrapper) => w.find("[data-testid=voice-button]");
const strip = (w: VueWrapper) => w.find("[data-testid=voice-strip]");
const notice = (w: VueWrapper) => w.find("[data-testid=voice-notice]");
const status = (w: VueWrapper) => w.get("p.sr-only[role='status']");
const input = (w: VueWrapper) => w.find<HTMLInputElement>("input:not([type=file])");
const cancelButton = (w: VueWrapper) =>
  w
    .get("[data-testid=voice-strip]")
    .findAll("button")
    .find((b) => b.text() === "Cancelar")!;

/** Grabación falsa: `stop` entrega `blob`; `cut()` hace como si el navegador cortara la pista. */
function fakeRecording(blob: Blob | null = new Blob(["webm"])) {
  let onCut = () => {};
  const rec = { stop: vi.fn(async () => blob), cancel: vi.fn() };
  engine.startRecording.mockImplementation(async (cut: () => void) => {
    onCut = cut;
    return rec;
  });
  return { rec, cut: () => onCut() };
}

const logoutCalls = () =>
  fetchMock.mock.calls.filter((c) => String((c[0] as Request).url).includes("/api/auth/logout"));
/** «Cerrar sesión» está en el menú (AppHeader): aquí basta con lo que hace la sesión. */
const logout = () => void useSessionStore().logout();

const ok = (data: TranscriptionOut) => ({ ok: true, data });
const ko = (failure: VoiceFailure) => ({ ok: false, failure });

async function press(w: VueWrapper) {
  await mic(w).trigger("click");
  await flushPromises();
}

/** Graba y para: deja la transcripción subida y en cola. */
async function dictate(w: VueWrapper) {
  await press(w);
  await press(w);
}

// El primer import() dinámico tarda más que flushPromises: se carga antes.
beforeAll(async () => {
  await import("./voice/engine");
});
beforeEach(() => {
  fetchMock.mockReset();
  for (const fn of Object.values(engine)) fn.mockReset();
  getOverdue.mockResolvedValue({ ok: true, data: { count: 0, amount: "0.00" } });
  engine.toWav.mockResolvedValue({ wav: WAV, seconds: 3 });
  engine.uploadAudio.mockResolvedValue(ok({ id: ID, status: "queued" }));
  engine.cancelTranscription.mockResolvedValue(undefined);
  sessionStorage.clear();
  localStorage.clear();
  document.cookie = "kapataz_csrf=token";
  installFakeMicrophone();
  vi.stubGlobal("isSecureContext", true);
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("ChatView: botón del micrófono", () => {
  it("CA-VO-01: «Dictar» va a la izquierda del campo req('RF-VO-01')", async () => {
    const w = await mountChat();
    const form = w.get("form").element;
    expect(form.firstElementChild!.contains(mic(w).element)).toBe(true);
    expect(form.firstElementChild!.contains(input(w).element)).toBe(false);
    expect(mic(w).attributes("aria-label")).toBe("Dictar");
    expect(input(w).exists()).toBe(true);
  });

  it("CA-VO-02: con el chat bloqueado no hay botón; al volver, aparece req('RF-VO-01')", async () => {
    const w = await mountChat();
    const chat = useChatStore();
    chat.blockAssistant("limit", PERIOD_END);
    await flushPromises();
    expect(mic(w).exists()).toBe(false);
    chat.blockAssistant("subscription");
    await flushPromises();
    expect(mic(w).exists()).toBe(false);
    chat.problem = null;
    await flushPromises();
    expect(mic(w).exists()).toBe(true);
  });

  it("CA-VO-03: sin MediaRecorder, sin getUserMedia o fuera de HTTPS no hay botón req('RF-VO-01')", async () => {
    vi.stubGlobal("MediaRecorder", undefined);
    let w = await mountChat();
    expect(mic(w).exists()).toBe(false);
    expect(input(w).exists()).toBe(true);
    w.unmount();

    installFakeMicrophone();
    vi.stubGlobal("navigator", { ...navigator, mediaDevices: undefined });
    w = await mountChat();
    expect(mic(w).exists()).toBe(false);
    w.unmount();

    installFakeMicrophone();
    vi.stubGlobal("isSecureContext", false);
    w = await mountChat();
    expect(mic(w).exists()).toBe(false);
  });
});

describe("ChatView: grabación", () => {
  it("CA-VO-04: al pulsar, graba, cambia el nombre del botón y lo anuncia una vez req('RF-VO-01') req('RNF-10')", async () => {
    fakeRecording();
    const w = await mountChat();
    (mic(w).element as HTMLElement).focus();
    await press(w);
    expect(engine.startRecording).toHaveBeenCalledOnce();
    expect(mic(w).attributes("aria-label")).toBe("Parar y transcribir");
    expect(strip(w).text()).toContain("Grabando");
    expect(strip(w).text()).toContain("0:00");
    expect(status(w).text()).toBe("Grabando. Pulsa otra vez para parar.");
    // CA-VO-23: el foco se queda en el botón, que sigue siendo el mismo.
    expect(document.activeElement).toBe(mic(w).element);
  });

  it("CA-VO-04: grabar otra vez vuelve a anunciarlo, aunque la frase sea la misma req('RF-VO-01') req('RNF-10')", async () => {
    fakeRecording();
    const w = await mountChat();
    const said: string[] = [];
    const region = status(w).element;
    const observer = new MutationObserver(() => said.push(region.textContent ?? ""));
    observer.observe(region, { childList: true, characterData: true, subtree: true });
    await press(w);
    await cancelButton(w).trigger("click");
    await flushPromises();
    await press(w);
    observer.disconnect();
    const recording = "Grabando. Pulsa otra vez para parar.";
    expect(said.filter((text) => text === recording)).toHaveLength(2);
    expect(status(w).text()).toBe(recording);
  });

  it("CA-VO-05: mientras graba no hay campo ni «Enviar», y el borrador se conserva req('RF-VO-01')", async () => {
    fakeRecording();
    const w = await mountChat();
    await input(w).setValue("Presupuesto para");
    await press(w);
    expect(input(w).exists()).toBe(false);
    expect(w.find("button[type='submit']").exists()).toBe(false);
    await cancelButton(w).trigger("click");
    await flushPromises();
    expect((input(w).element as HTMLInputElement).value).toBe("Presupuesto para");
  });

  it("CA-VO-06: a los 50 s, cuenta atrás y anuncio; a los 60 s para sola y sube req('RF-VO-01')", async () => {
    vi.useFakeTimers({
      toFake: ["Date", "setTimeout", "clearTimeout", "setInterval", "clearInterval"],
    });
    const { rec } = fakeRecording();
    const w = await mountChat();
    await press(w);
    vi.advanceTimersByTime(12_000);
    await flushPromises();
    expect(strip(w).text()).toContain("0:12");
    vi.advanceTimersByTime(38_000);
    await flushPromises();
    expect(strip(w).text()).toContain("Quedan 10 s");
    expect(strip(w).text()).not.toContain("Grabando");
    expect(status(w).text()).toBe("Quedan 10 segundos.");
    expect(rec.stop).not.toHaveBeenCalled();
    vi.advanceTimersByTime(10_000);
    await flushPromises();
    expect(rec.stop).toHaveBeenCalledOnce();
    expect(engine.uploadAudio).toHaveBeenCalledWith(WAV);
  });

  it("CA-VO-07: «Cancelar» y Escape paran sin subir, sueltan el micrófono y devuelven el foco req('RF-VO-01') req('RNF-10')", async () => {
    const { rec } = fakeRecording();
    const w = await mountChat();
    await input(w).setValue("hola");
    await press(w);
    (cancelButton(w).element as HTMLElement).focus();
    await cancelButton(w).trigger("click");
    await flushPromises();
    expect(rec.cancel).toHaveBeenCalledOnce();
    expect(document.activeElement).toBe(mic(w).element);

    await press(w);
    await w.get("form").trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(rec.cancel).toHaveBeenCalledTimes(2);
    expect(engine.uploadAudio).not.toHaveBeenCalled();
    expect(strip(w).exists()).toBe(false);
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
    expect(document.activeElement).toBe(mic(w).element);
  });

  it("CA-VO-08: menos de 0,5 s no se sube y avisa req('RF-VO-01')", async () => {
    fakeRecording();
    engine.toWav.mockResolvedValue({ wav: WAV, seconds: 0.4 });
    const w = await mountChat();
    await dictate(w);
    expect(engine.uploadAudio).not.toHaveBeenCalled();
    expect(notice(w).text()).toContain("La grabación es demasiado corta.");

    fakeRecording(null);
    await dictate(w);
    expect(engine.uploadAudio).not.toHaveBeenCalled();
    expect(notice(w).text()).toContain("La grabación es demasiado corta.");
  });

  it("CA-VO-09: ocultar la pestaña para y sube lo grabado req('RF-VO-01')", async () => {
    const { rec } = fakeRecording();
    const w = await mountChat();
    await press(w);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    expect(rec.stop).toHaveBeenCalledOnce();
    expect(engine.uploadAudio).toHaveBeenCalledWith(WAV);
  });

  it("si el navegador corta la pista sin datos, «Se ha cortado la grabación» req('RF-VO-01')", async () => {
    const { cut } = fakeRecording(null);
    const w = await mountChat();
    await press(w);
    cut();
    await flushPromises();
    expect(notice(w).text()).toContain("Se ha cortado la grabación.");
    expect(engine.uploadAudio).not.toHaveBeenCalled();
  });

  it("CA-VO-10: salir del chat suelta el micrófono o cancela la transcripción en curso req('RF-VO-01') req('RF-VO-03')", async () => {
    const { rec } = fakeRecording();
    let w = await mountChat();
    await press(w);
    await router.push("/documentos");
    w.unmount();
    wrapper = null;
    expect(rec.cancel).toHaveBeenCalledOnce();

    engine.fetchTranscription.mockResolvedValue(ok({ id: ID, status: "running" }));
    w = await mountChat();
    await dictate(w);
    w.unmount();
    wrapper = null;
    expect(engine.cancelTranscription).toHaveBeenCalledWith(ID);
  });

  it("sin aceptar el aviso de IA no se graba nada req('RNF-01')", async () => {
    fakeRecording();
    const w = await mountChat();
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    await press(w);
    const aiNotice = useAiNoticeStore();
    expect(aiNotice.asking).toBe(true);
    await aiNotice.decline();
    await flushPromises();
    expect(engine.startRecording).not.toHaveBeenCalled();
  });

  it("cerrar sesión cancela la transcripción antes de salir req('RF-VO-03')", async () => {
    fakeRecording();
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const w = await mountChat();
    let cancelled: () => void = () => {};
    engine.cancelTranscription.mockReturnValue(new Promise<void>((r) => (cancelled = r)));
    await dictate(w);
    logout();
    await flushPromises();
    expect(engine.cancelTranscription).toHaveBeenCalledWith(ID);
    // El logout espera al DELETE: con la sesión ya cerrada, el servidor no lo aceptaría.
    expect(logoutCalls()).toHaveLength(0);
    cancelled();
    await flushPromises();
    expect(logoutCalls()).toHaveLength(1);
  });

  it("si el DELETE no responde, cerrar sesión sigue a los 2 s req('RF-VO-03')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    engine.cancelTranscription.mockReturnValue(new Promise<void>(() => {}));
    const w = await mountChat();
    await dictate(w);
    logout();
    await flushPromises();
    vi.advanceTimersByTime(1_900);
    await flushPromises();
    expect(logoutCalls()).toHaveLength(0);
    vi.advanceTimersByTime(100);
    await flushPromises();
    expect(logoutCalls()).toHaveLength(1);
  });

  it("si el chat se bloquea mientras se dicta, suelta el micrófono y el foco va a los avisos req('RF-VO-01') req('RNF-10')", async () => {
    const { rec } = fakeRecording();
    const w = await mountChat();
    await press(w);
    (mic(w).element as HTMLElement).focus();
    useChatStore().blockAssistant("limit", PERIOD_END);
    await flushPromises();
    expect(rec.cancel).toHaveBeenCalledOnce();
    expect(mic(w).exists()).toBe(false);
    // CA-VO-23: el foco no se queda en el cuerpo de la página.
    const focused = document.activeElement as HTMLElement;
    expect(focused).not.toBe(document.body);
    expect(focused.textContent).toContain("Has llegado al límite de IA de este mes");
  });
});

describe("ChatView: transcripción", () => {
  it("CA-VO-14: «Enviando el audio…», «En cola…» y «Transcribiendo…», consultando cada segundo req('RF-VO-02')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    let release: (v: unknown) => void = () => {};
    engine.uploadAudio.mockReturnValue(new Promise((r) => (release = r)));
    engine.fetchTranscription
      .mockResolvedValueOnce(ok({ id: ID, status: "queued" }))
      .mockResolvedValueOnce(ok({ id: ID, status: "running" }));
    const w = await mountChat();
    await dictate(w);
    expect(strip(w).text()).toContain("Enviando el audio…");
    expect(mic(w).attributes("aria-busy")).toBe("true");
    release(ok({ id: ID, status: "queued" }));
    await flushPromises();
    expect(strip(w).text()).toContain("En cola…");
    expect(status(w).text()).toBe("En cola.");
    expect(engine.fetchTranscription).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect(engine.fetchTranscription).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect(engine.fetchTranscription).toHaveBeenCalledTimes(2);
    expect(strip(w).text()).toContain("Transcribiendo…");
  });

  it("CA-VO-15: el texto se añade al campo, con el foco y el cursor al final, y no se envía req('RF-VO-01') req('RF-VO-02')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    engine.fetchTranscription.mockResolvedValue(
      ok({ id: ID, status: "done", text: "tres puntos de luz" }),
    );
    const w = await mountChat();
    await input(w).setValue("Presupuesto para Ana:");
    await dictate(w);
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    const field = input(w).element as HTMLInputElement;
    expect(field.value).toBe("Presupuesto para Ana: tres puntos de luz");
    expect(document.activeElement).toBe(field);
    expect(field.selectionStart).toBe(field.value.length);
    expect(status(w).text()).toBe("Texto añadido. Revísalo antes de enviarlo.");
    expect(
      fetchMock.mock.calls.some((c) => String((c[0] as Request).url).includes("/api/chat")),
    ).toBe(false);
    expect(engine.cancelTranscription).not.toHaveBeenCalled();
  });

  it("CA-VO-15: sin espacio de más si el campo está vacío o acaba en espacio req('RF-VO-01')", async () => {
    fakeRecording();
    engine.uploadAudio.mockResolvedValue(ok({ id: ID, status: "done", text: " hola " }));
    const w = await mountChat();
    await dictate(w);
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
    await input(w).setValue("Ana ");
    await dictate(w);
    expect((input(w).element as HTMLInputElement).value).toBe("Ana hola");
  });

  it("CA-VO-16: «Cancelar» en cola pide el DELETE, deja de consultar y no cambia el campo req('RF-VO-03')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    engine.fetchTranscription.mockResolvedValue(ok({ id: ID, status: "queued" }));
    const w = await mountChat();
    await input(w).setValue("hola");
    await dictate(w);
    await cancelButton(w).trigger("click");
    await flushPromises();
    expect(engine.cancelTranscription).toHaveBeenCalledWith(ID);
    vi.advanceTimersByTime(5_000);
    await flushPromises();
    expect(engine.fetchTranscription).not.toHaveBeenCalled();
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
    expect(document.activeElement).toBe(mic(w).element);
  });

  it("cancelar mientras sube cancela la transcripción cuando el servidor la crea req('RF-VO-03')", async () => {
    fakeRecording();
    let release: (v: unknown) => void = () => {};
    engine.uploadAudio.mockReturnValue(new Promise((r) => (release = r)));
    const w = await mountChat();
    await dictate(w);
    await cancelButton(w).trigger("click");
    release(ok({ id: ID, status: "queued" }));
    await flushPromises();
    expect(engine.cancelTranscription).toHaveBeenCalledWith(ID);
    expect(strip(w).exists()).toBe(false);
  });

  it("CA-VO-17: a los 20 s en cola, «Está tardando más de lo normal…» req('RF-VO-01')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    engine.fetchTranscription.mockResolvedValue(ok({ id: ID, status: "queued" }));
    const w = await mountChat();
    await dictate(w);
    for (let i = 0; i < 19; i++) {
      vi.advanceTimersByTime(1_000);
      await flushPromises();
    }
    expect(strip(w).text()).not.toContain("Está tardando");
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect(strip(w).text()).toContain("Está tardando más de lo normal…");
  });

  it("un corte de red al consultar no es el final: sigue preguntando req('RF-VO-01')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    engine.fetchTranscription
      .mockResolvedValueOnce(ko({ kind: "offline" }))
      .mockResolvedValueOnce(ok({ id: ID, status: "done", text: "hola" }));
    const w = await mountChat();
    await dictate(w);
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect(notice(w).exists()).toBe(false);
    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
  });
});

describe("ChatView: errores de la voz", () => {
  it("CA-VO-18: permiso denegado, sin micrófono y micrófono ocupado req('RF-VO-01') req('RNF-10')", async () => {
    const cases: Array<["denied" | "noDevice" | "busyDevice", string]> = [
      ["denied", "Kapataz no puede usar el micrófono"],
      ["noDevice", "No hay ningún micrófono disponible. Puedes escribir el mensaje."],
      ["busyDevice", "Otra aplicación está usando el micrófono. Ciérrala o escribe el mensaje."],
    ];
    const w = await mountChat();
    for (const [failure, text] of cases) {
      engine.startRecording.mockRejectedValueOnce(new MicrophoneError(failure));
      await press(w);
      expect(notice(w).text()).toContain(text);
      expect(mic(w).exists()).toBe(true);
      expect(input(w).exists()).toBe(true);
      expect(document.activeElement).toBe(mic(w).element);
    }
    engine.startRecording.mockRejectedValueOnce(new MicrophoneError("denied"));
    await press(w);
    expect(notice(w).text()).toContain(
      "Actívalo en los ajustes del navegador o escribe el mensaje.",
    );
  });

  it("CA-VO-19: sin red, «Volver a intentarlo» sube el mismo audio sin grabar otra vez req('RF-VO-01')", async () => {
    fakeRecording();
    let release: (v: unknown) => void = () => {};
    engine.uploadAudio
      .mockResolvedValueOnce(ko({ kind: "offline" }))
      .mockReturnValueOnce(new Promise((r) => (release = r)));
    const w = await mountChat();
    await dictate(w);
    expect(notice(w).text()).toContain("No hay conexión. El audio no se ha enviado.");
    // El audio solo está aquí: una versión nueva pregunta antes de recargar (RF-MO-04).
    expect(hasUnsavedWork()).toBe(true);
    expect(document.activeElement).toBe(mic(w).element);
    const again = notice(w)
      .findAll("button")
      .find((b) => b.text() === "Volver a intentarlo")!;
    (again.element as HTMLElement).focus();
    await again.trigger("click");
    await flushPromises();
    // CA-VO-23: el aviso desaparece con el botón enfocado; el foco vuelve al micrófono, y con él
    // Escape sigue cancelando (CA-VO-16).
    expect(notice(w).exists()).toBe(false);
    expect(strip(w).text()).toContain("Enviando el audio…");
    expect(document.activeElement).toBe(mic(w).element);
    release(ok({ id: ID, status: "done", text: "hola" }));
    await flushPromises();
    expect(engine.uploadAudio).toHaveBeenCalledTimes(2);
    expect(engine.uploadAudio.mock.calls[1]![0]).toBe(WAV);
    expect(engine.startRecording).toHaveBeenCalledOnce();
    expect(engine.toWav).toHaveBeenCalledOnce();
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
  });

  it("CA-VO-20 y CA-VO-22: cada motivo muestra su texto y el campo no cambia req('RF-VO-01') req('RNF-11')", async () => {
    const cases: Array<[unknown, unknown, string]> = [
      [ko({ kind: "inProgress" }), null, "Ya estás dictando en otra ventana."],
      [ko({ kind: "tooMany", seconds: 12 }), null, "Espera 12 s y vuelve a intentarlo."],
      [ko({ kind: "busy", seconds: 30 }), null, "Ahora no se puede dictar. Espera 30 s"],
      [ko({ kind: "dailyLimit" }), null, "Has llegado al límite de dictado de hoy."],
      [ko({ kind: "prepareFailed" }), null, "No se ha podido preparar el audio."],
      [ko({ kind: "failed" }), null, "No se ha podido transcribir."],
      [
        ok({ id: ID, status: "queued" }),
        ko({ kind: "gone" }),
        "La transcripción ya no está disponible.",
      ],
      [
        ok({ id: ID, status: "queued" }),
        ok({ id: ID, status: "failed", code: "no-se-ha-entendido" }),
        "No he entendido el audio.",
      ],
      [
        ok({ id: ID, status: "queued" }),
        ok({ id: ID, status: "failed", code: "fallo-de-transcripcion" }),
        "No se ha podido transcribir.",
      ],
      [
        ko({ kind: "assistant", block: null, periodEnd: null }),
        null,
        "No se ha podido transcribir.",
      ],
    ];
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeRecording();
    const w = await mountChat();
    await input(w).setValue("lo escrito");
    for (const [upload, poll, text] of cases) {
      engine.uploadAudio.mockResolvedValueOnce(upload);
      if (poll) engine.fetchTranscription.mockResolvedValueOnce(poll);
      await dictate(w);
      vi.advanceTimersByTime(1_000);
      await flushPromises();
      expect(notice(w).text(), text).toContain(text);
      expect((input(w).element as HTMLInputElement).value).toBe("lo escrito");
    }
  });

  it("la conversión que falla en el navegador avisa sin subir nada req('RF-VO-02')", async () => {
    fakeRecording();
    engine.toWav.mockRejectedValue(new Error("decode"));
    const w = await mountChat();
    await dictate(w);
    expect(notice(w).text()).toContain("No se ha podido preparar el audio.");
    expect(engine.uploadAudio).not.toHaveBeenCalled();
  });

  it("CA-VO-21: asistente-no-disponible deja el chat en límite y el botón desaparece req('RF-VO-01') req('RNF-10')", async () => {
    fakeRecording();
    engine.uploadAudio.mockResolvedValue(
      ko({ kind: "assistant", block: "limit", periodEnd: PERIOD_END }),
    );
    const w = await mountChat();
    await dictate(w);
    const chat = useChatStore();
    expect(chat.problem).toBe("limit");
    expect(chat.limitEnd).toBe(PERIOD_END);
    expect(mic(w).exists()).toBe(false);
    expect(w.text()).toContain("Has llegado al límite de IA de este mes");
    // CA-VO-23: el foco no se queda en el botón que ha desaparecido.
    expect(document.activeElement).not.toBe(document.body);
  });

  it("CA-VO-21: con la suscripción terminada, el chat pasa a su estado req('RF-VO-01') req('RN-12')", async () => {
    fakeRecording();
    engine.uploadAudio.mockResolvedValue(
      ko({ kind: "assistant", block: "subscription", periodEnd: null }),
    );
    const w = await mountChat();
    await dictate(w);
    expect(useChatStore().problem).toBe("subscription");
    expect(mic(w).exists()).toBe(false);
    expect(w.text()).toContain("Tu suscripción ha terminado");
  });

  it("escribir o volver a dictar retira el aviso de la voz req('RF-VO-01')", async () => {
    fakeRecording();
    engine.uploadAudio.mockResolvedValue(ko({ kind: "failed" }));
    const w = await mountChat();
    await dictate(w);
    expect(notice(w).exists()).toBe(true);
    await input(w).setValue("a");
    expect(notice(w).exists()).toBe(false);
    await dictate(w);
    expect(notice(w).exists()).toBe(true);
    await press(w);
    expect(notice(w).exists()).toBe(false);
  });

  it("una sesión caducada al subir la cierra el cliente: la voz no añade otro aviso req('RF-AC-01')", async () => {
    fakeRecording();
    engine.uploadAudio.mockResolvedValue(ko({ kind: "signedOut" }));
    const w = await mountChat();
    await dictate(w);
    expect(notice(w).exists()).toBe(false);
  });
});
