import { createHash } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { aiNoticeStale } from "@/api/aiNotice";
import { api } from "@/api/client";
import { navigation } from "@/api/space";
import settingsTexts from "@/i18n/settings";
import AiNoticeSheet from "@/features/aiNotice/AiNoticeSheet.vue";
import AiNoticeText from "@/features/aiNotice/AiNoticeText.vue";
import { PENDING_NOTICE, testUser } from "@/test/user";
import { AI_NOTICE_VERSION, useAiNoticeStore } from "./aiNotice";
import { useSessionStore } from "./session";

const problem = (status: number, slug: string) =>
  new Response(JSON.stringify({ type: `/problemas/${slug}`, status }), {
    status,
    headers: { "Content-Type": "application/problem+json" },
  });
let w: VueWrapper;

/** La hoja, con alguien que espera para usar la IA. */
async function ask() {
  useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
  const notice = useAiNoticeStore();
  w = mount(AiNoticeSheet, { attachTo: document.body });
  const answered = vi.fn();
  void notice.ensure().then(answered);
  await flushPromises();
  return { notice, answered };
}
const button = (text: string) => w.findAll("button").find((b) => b.text() === text)!;
async function click(text: string) {
  await button(text).trigger("click");
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  fetchMock.mockReset();
  aiNoticeStale.value = false;
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => w?.unmount());

describe("Aviso de IA (docs/11 §4.1)", () => {
  it("con el aviso aceptado no pregunta req('RNF-01')", async () => {
    useSessionStore().user = testUser();
    const notice = useAiNoticeStore();
    expect(await notice.ensure()).toBe(true);
    expect(notice.asking).toBe(false);
  });

  it("dice qué se envía, a quién, qué guarda y qué no se envía req('RNF-01')", async () => {
    await ask();
    const text = w.get("[role='dialog']").text();
    expect(text).toContain("Claude, de Anthropic");
    expect(text).toContain("[CLIENTE_1]");
    expect(text).toContain("no una persona");
    expect(text).toContain("los datos de tu cuenta que hagan falta");
    expect(text).toContain("PDF, fotos y audios no se envían a la IA");
    expect(text).toContain("Lo borra en 30 días");
    expect(text).toContain("puede equivocarse");
    expect(text).toContain("contacto@kodigolab.es");
    // Lo que R-01 acepta no se promete (S10-25).
    expect(text).toContain("puede escaparse alguno");
    // El foco empieza en el título: se lee desde el principio y un Intro no acepta nada.
    expect(document.activeElement).toBe(w.get("[role='dialog'] h2").element);
  });

  it("al aceptar guarda la versión que se ha leído y deja seguir req('RNF-01')", async () => {
    const { notice, answered } = await ask();
    fetchMock.mockResolvedValue(Response.json(testUser()));
    await click("Entendido, continuar");
    const request = fetchMock.mock.calls[0]![0] as Request;
    expect(new URL(request.url).pathname).toBe("/api/auth/ai-notice");
    expect(await request.json()).toEqual({ version: AI_NOTICE_VERSION });
    expect(answered).toHaveBeenCalledWith(true);
    expect(notice.pending).toBe(false);
    expect(w.find("[role='dialog']").exists()).toBe(false);
  });

  it("con «Ahora no» no se guarda nada y vuelve a preguntar la próxima vez req('RNF-01')", async () => {
    const { notice, answered } = await ask();
    await click("Ahora no");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(answered).toHaveBeenCalledWith(false);
    void notice.ensure();
    expect(notice.asking).toBe(true);
  });

  it("sin red, la hoja sigue abierta y lo dice req('RNF-01') req('RNF-08')", async () => {
    const { answered } = await ask();
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await click("Entendido, continuar");
    expect(w.get("[role='alert']").text()).toContain("No se ha podido guardar");
    expect(answered).not.toHaveBeenCalled();
  });

  it("si el texto ya es otro, pide recargar y no lo da por aceptado req('RNF-01')", async () => {
    const { notice, answered } = await ask();
    fetchMock.mockResolvedValue(problem(409, "aviso-de-ia-cambiado"));
    await click("Entendido, continuar");
    expect(answered).toHaveBeenCalledWith(false);
    expect(notice.pending).toBe(true);
    expect(w.get("[role='dialog']").text()).toContain("Recargar la página");
  });

  it("un 403 del aviso en cualquier ruta pide recargar; otro 403, no req('RNF-01')", async () => {
    fetchMock.mockResolvedValueOnce(problem(403, "suscripcion-inactiva"));
    await api.POST("/api/chat", { body: { message: "hola" } });
    expect(aiNoticeStale.value).toBe(false);
    fetchMock.mockResolvedValueOnce(problem(403, "aviso-de-ia-pendiente"));
    await api.POST("/api/chat", { body: { message: "hola" } });
    expect(aiNoticeStale.value).toBe(true);
  });

  it("al cerrarse la sesión se cierra la hoja y no se usa la IA req('RNF-01')", async () => {
    const { notice, answered } = await ask();
    useSessionStore().clear();
    await flushPromises();
    expect(notice.asking).toBe(false);
    expect(answered).toHaveBeenCalledWith(false);
  });

  it("una respuesta que llega tras cerrar la sesión no la reabre req('RNF-08')", async () => {
    await ask();
    let resolve: (r: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise((r) => (resolve = r)));
    await click("Entendido, continuar");
    useSessionStore().clear();
    resolve(Response.json(testUser()));
    await flushPromises();
    expect(useSessionStore().user).toBeNull();
  });

  it("S10-29: si en otra pestaña ha entrado otra persona, no se sigue con lo de esta req('RNF-01') req('RF-AC-05')", async () => {
    const reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
    const { answered } = await ask();
    fetchMock.mockResolvedValue(Response.json(testUser({ user_id: "berta" })));
    await click("Entendido, continuar");
    expect(answered).toHaveBeenCalledWith(false);
    expect(useSessionStore().user).toBeNull();
    expect(reload).toHaveBeenCalledWith("/");
    reload.mockRestore();
  });

  it("S10-26: cada versión tiene su texto; cambiarlo exige otra versión req('RNF-01')", () => {
    // Si falla porque has cambiado el texto: versión nueva en el servidor y aquí, y añade su huella
    // sin borrar las anteriores. Es lo que demuestra qué aceptó cada persona.
    const TEXTS: Record<string, string> = {
      "2026-12-27": "a9271bff69fa26480671a8cef030e6cfb8ff41e5af34db2c43cb12b745572d6d",
      "2026-12-30": "2d9ad2800dadc8dc9cacc942a62c3db5d7a2d9434308ba08b54465f332dfc162",
    };
    // Los párrafos, como se ven: uno nuevo también cambia la huella.
    w = mount(AiNoticeText);
    const paragraphs = w.findAll("p").map((p) => p.text());
    const text = [settingsTexts.aiNotice.title, ...paragraphs].join("\n");
    expect(createHash("sha256").update(text).digest("hex")).toBe(TEXTS[AI_NOTICE_VERSION]);
  });
});
