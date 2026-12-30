import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

// El aviso de vencidas pide lo suyo al abrir el chat vacío; aquí no hay vencidas, para que no
// consuma las respuestas preparadas para el chat (sus pruebas, en OverdueNotice.test.ts).
const getOverdue = vi.hoisted(() => vi.fn());
vi.mock("@/features/invoices/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/invoices/api")>()),
  getOverdue,
}));

import { useChatStore } from "@/stores/chat";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import ChatView from "./ChatView.vue";
import {
  CONV_ID,
  DOC_ID,
  PERIOD_END,
  PROPOSAL_ID,
  chatStream,
  entity,
  problem,
  proposal,
  proposedQuote,
  step,
} from "./testing";
import { PENDING_NOTICE, testUser } from "@/test/user";
import { useAiNoticeStore } from "@/stores/aiNotice";

const USER = testUser();
let wrapper: VueWrapper | null = null;

async function mountChat() {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = USER;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: ChatView },
      { path: "/conversaciones", name: "conversations", component: { template: "<div />" } },
      { path: "/documentos", name: "documents", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: { template: "<div />" } },
      { path: "/presupuestos/:id", name: "quote", component: { template: "<div />" } },
      { path: "/facturas", name: "invoices", component: { template: "<div />" } },
      { path: "/acceso", name: "login", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  wrapper = mount(ChatView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return wrapper;
}

const input = (w: VueWrapper) => w.get<HTMLInputElement>("input:not([type=file])");
const sendButton = (w: VueWrapper) => w.get("button[type='submit']");
const log = (w: VueWrapper) => w.get("[role='log']");
const status = (w: VueWrapper) => w.get("p.sr-only[role='status']");
const live = (w: VueWrapper) => w.find("main > div[aria-hidden='true']");
const buttonNamed = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().includes(text));

async function say(w: VueWrapper, text: string) {
  await input(w).setValue(text);
  await w.get("form").trigger("submit");
  await flushPromises();
}

function respondWith(events: Array<[string, unknown?]>) {
  const stream = chatStream();
  for (const [event, data] of events) stream.send(event, data);
  stream.close();
  return stream.response();
}

const answer = (text: string, extra: Array<[string, unknown?]> = []) =>
  respondWith([
    ["conversation", { conversation_id: CONV_ID }],
    ["token", { text }],
    ...extra,
    ["done"],
  ]);

beforeEach(() => {
  fetchMock.mockReset();
  getOverdue.mockResolvedValue({ ok: true, data: { count: 0, amount: "0.00" } });
  sessionStorage.clear();
  localStorage.clear();
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("chat: aviso de vencidas", () => {
  it("CA-FA-11: con facturas vencidas, el chat vacío enseña el aviso con enlace req('RF-FA-14')", async () => {
    getOverdue.mockResolvedValue({ ok: true, data: { count: 1, amount: "80.00" } });
    const w = await mountChat();
    const notice = w.get("[data-testid=overdue-notice]");
    expect(notice.text()).toContain("Tienes 1 factura vencida");
    expect(notice.get("a").attributes("href")).toBe("/facturas?estado=overdue");
  });

  it("con mensajes en la conversación el aviso no está req('RF-FA-14')", async () => {
    getOverdue.mockResolvedValue({ ok: true, data: { count: 1, amount: "80.00" } });
    fetchMock.mockResolvedValue(answer("Hola"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    expect(w.find("[data-testid=overdue-notice]").exists()).toBe(false);
  });
});

describe("chat: un turno", () => {
  it("CA-CH-01: el mensaje aparece antes de la respuesta y la burbuja muestra los puntos req('RNF-04')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const w = await mountChat();
    await say(w, "¿Cuánto facturé?");
    expect(log(w).text()).toContain("¿Cuánto facturé?");
    expect(live(w).exists()).toBe(true);
    expect(live(w).text()).toContain("El asistente está escribiendo");
    expect(w.find("button[type='submit']").exists()).toBe(false);
    expect(buttonNamed(w, "Parar")!.attributes("aria-label")).toBe("Parar la respuesta");
    expect(input(w).element).toBe(document.activeElement);
    stream.send("done");
    stream.close();
    await flushPromises();
  });

  it("CA-CH-02/03: la frase de la herramienta aparece al llegar `tool`, se sustituye y la retira el primer token req('RNF-04')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const w = await mountChat();
    await say(w, "hola");
    stream.send("tool", { tool: "total_facturado" });
    await vi.waitFor(() => expect(live(w).text()).toContain("Consultando tus facturas…"));
    expect(live(w).text()).not.toContain("El asistente está escribiendo");
    stream.send("tool", { tool: "inventada" });
    await vi.waitFor(() => expect(live(w).text()).toContain("Consultando tus datos…"));
    expect(w.html()).not.toContain("total_facturado");
    expect(w.html()).not.toContain("inventada");
    // El lector de pantalla recibe la frase de la primera herramienta, una sola vez.
    expect(status(w).text()).toBe("Consultando tus facturas…");
    stream.send("token", { text: "Listo" });
    await vi.waitFor(() => expect(live(w).text()).toBe("Listo"));
    expect(status(w).text()).toBe("Consultando tus facturas…");
    stream.send("done");
    stream.close();
    await flushPromises();
    expect(status(w).text()).toBe("");
  });

  it("CA-CH-04: los tokens van a un nodo aria-hidden y el mensaje completo entra una vez en el log req('RF-CO-01')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const w = await mountChat();
    await say(w, "hola");
    stream.send("token", { text: "Hola, " });
    stream.send("token", { text: "soy el asistente." });
    await vi.waitFor(() => expect(live(w).text()).toBe("Hola, soy el asistente."));
    expect(log(w).text()).not.toContain("soy el asistente");
    expect(log(w).attributes("aria-live")).toBe("polite");
    expect(log(w).attributes("aria-relevant")).toBe("additions");
    expect(w.findAll("[aria-live]")).toHaveLength(1);
    stream.send("done");
    stream.close();
    await flushPromises();
    expect(log(w).text()).toContain("Hola, soy el asistente.");
    expect(live(w).exists()).toBe(false);
    expect(log(w).findAll("li")).toHaveLength(2);
  });

  it("CA-CH-05: con 10 s sin eventos sale «Está tardando más de lo normal» y se anuncia una vez req('RNF-04')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const stream = chatStream();
      fetchMock.mockResolvedValue(stream.response());
      const w = await mountChat();
      await say(w, "hola");
      expect(w.text()).not.toContain("Está tardando más de lo normal");
      vi.advanceTimersByTime(10_000);
      await flushPromises();
      expect(live(w).text()).toContain("Está tardando más de lo normal. Sigue trabajando en ello.");
      expect(status(w).text()).toBe("Está tardando más de lo normal. Sigue trabajando en ello.");
      stream.send("token", { text: "Ya" });
      await vi.waitFor(() => expect(live(w).text()).toBe("Ya"));
      stream.send("done");
      stream.close();
      await flushPromises();
    } finally {
      vi.useRealTimers();
    }
  });

  it("CA-CH-06: durante el turno «Parar» sustituye a «Enviar», Intro no envía y «Nueva conversación» está desactivado con su motivo req('RNF-10')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const w = await mountChat();
    await say(w, "uno");
    await say(w, "dos");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(w.find("button[type='submit']").exists()).toBe(false);
    // El texto que se siga escribiendo se conserva.
    expect((input(w).element as HTMLInputElement).value).toBe("dos");
    const fresh = buttonNamed(w, "Nueva conversación")!;
    expect(fresh.attributes("aria-disabled")).toBe("true");
    const reason = w.get(`#${fresh.attributes("aria-describedby")}`);
    expect(reason.text()).toBe("Espera a que el asistente termine.");
    stream.send("done");
    stream.close();
    await flushPromises();
  });

  it("«Parar» deja lo recibido con «Respuesta interrumpida», y no corta con un doble clic req('RF-CO-01')", async () => {
    const stream = chatStream();
    fetchMock.mockImplementation((request: Request) => {
      request.signal.addEventListener("abort", () =>
        stream.fail(new DOMException("", "AbortError")),
      );
      return Promise.resolve(stream.response());
    });
    const now = vi.spyOn(performance, "now").mockReturnValue(1_000);
    const w = await mountChat();
    await say(w, "¿Cuánto facturé?");
    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("token", { text: "Este trimestre has" });
    await vi.waitFor(() => expect(live(w).text()).toContain("Este trimestre has"));
    now.mockReturnValue(1_300);
    await buttonNamed(w, "Parar")!.trigger("click");
    await flushPromises();
    expect(buttonNamed(w, "Parar")).toBeDefined();
    now.mockReturnValue(1_600);
    await buttonNamed(w, "Parar")!.trigger("click");
    await vi.waitFor(() => expect(log(w).text()).toContain("Este trimestre has"));
    expect(log(w).text()).toContain("Respuesta interrumpida");
    expect(sendButton(w).text()).toBe("Enviar");
    expect(w.find("[role='alert']").exists()).toBe(false);
    expect(buttonNamed(w, "Volver a intentarlo")).toBeUndefined();
    now.mockRestore();
  });

  it("CA-CH-07: al terminar el turno el foco sigue en el campo req('RNF-10')", async () => {
    fetchMock.mockResolvedValue(answer("Hola"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    expect(document.activeElement).toBe(input(w).element);
    expect(sendButton(w).attributes("aria-busy")).toBeUndefined();
  });

  it("sin mensajes se ve el estado vacío y no existe «Nueva conversación» req('RNF-10')", async () => {
    const w = await mountChat();
    expect(w.text()).toContain("Escribe lo que necesitas.");
    expect(buttonNamed(w, "Nueva conversación")).toBeUndefined();
  });
});

describe("chat: fuentes y panel", () => {
  const sources = [
    entity({ kind: "document", id: DOC_ID, imported: true, number: "2025-014" }),
    entity({ kind: "customer", number: null, issue_date: null, customer_name: "Reformas López" }),
  ];
  const withDetail: Array<[string, unknown?]> = [
    ["step", step({ arguments: { texto: "Reformas" } })],
  ];

  async function answered() {
    fetchMock.mockResolvedValue(
      respondWith([
        ["conversation", { conversation_id: CONV_ID }],
        ...withDetail,
        ["token", { text: "Tienes una factura." }],
        ["sources", { sources, truncated: false }],
        ["done"],
      ]),
    );
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("Tienes una factura."));
    return w;
  }

  it("CA-CH-23/28: la respuesta lleva «Fuentes» y «Cómo lo he calculado» plegado req('RF-CO-03')", async () => {
    const w = await answered();
    expect(w.get("section").attributes("aria-label")).toBe("Fuentes");
    expect(w.get("section a").attributes("href")).toBe(`/documentos/${DOC_ID}`);
    const panel = buttonNamed(w, "Cómo lo he calculado")!;
    expect(panel.attributes("aria-expanded")).toBe("false");
    expect(w.find("ol ol").exists()).toBe(false);
    // La región viva envuelve la lista: un <ol role="log"> dejaría de ser una lista.
    expect(log(w).element.tagName).toBe("DIV");
    expect(log(w).find(":scope > ol > li").exists()).toBe(true);
    await panel.trigger("click");
    expect(w.text()).toContain("Total facturado");
    expect(w.text()).toContain("«Reformas»");
  });

  it("CA-CH-27: ni el texto ni las fuentes enseñan referencias internas ni UUID req('RF-CO-03')", async () => {
    const w = await answered();
    expect(log(w).text()).not.toMatch(/\b[cdfp]\d\b/);
    expect(log(w).text()).not.toContain(DOC_ID);
    expect(log(w).text()).not.toContain(CONV_ID);
  });

  it("una respuesta sin herramientas ni fuentes no lleva encabezado ni botón req('RF-CO-03')", async () => {
    fetchMock.mockResolvedValue(answer("¿De qué cliente hablas?"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("¿De qué cliente hablas?"));
    expect(w.find("section").exists()).toBe(false);
    expect(buttonNamed(w, "Cómo lo he calculado")).toBeUndefined();
    expect(w.text()).not.toContain("Cómo lo calculé solo se ve");
  });

  it("CA-CH-33: tras recargar las fuentes siguen, el botón no y sale la nota req('RF-CO-07')", async () => {
    await answered();
    wrapper?.unmount();
    const w = await mountChat();
    expect(log(w).text()).toContain("Tienes una factura.");
    expect(w.find("section").exists()).toBe(true);
    expect(buttonNamed(w, "Cómo lo he calculado")).toBeUndefined();
    expect(w.text()).toContain("Cómo lo calculé solo se ve mientras no recargues la página.");
    expect(sessionStorage.getItem("kapataz.chat")).not.toContain("Reformas»");
  });

  it("CA-CH-10: la respuesta cortada no lleva fuentes ni panel y ofrece reintentar req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValue(
      respondWith([
        ...withDetail,
        ["token", { text: "Tienes tres" }],
        ["sources", { sources, truncated: false }],
        ["error", { code: "other", detail: "" }],
      ]),
    );
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("Tienes tres"));
    expect(log(w).find("[data-role='assistant']").classes()).toContain("border-danger");
    expect(log(w).text()).toContain("No se ha podido terminar la respuesta.");
    expect(w.find("section").exists()).toBe(false);
    expect(buttonNamed(w, "Cómo lo he calculado")).toBeUndefined();
    // «Volver a intentarlo» vive en el aviso, no duplicado en la burbuja.
    expect(w.findAll("button").filter((b) => b.text() === "Volver a intentarlo")).toHaveLength(1);
  });
});

describe("chat: errores y límite", () => {
  it("CA-CH-08: el límite deshabilita el campo, conserva el texto y enlaza a Documentos req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(
      respondWith([["error", { code: "limit_reached", detail: "tope", period_end: PERIOD_END }]]),
    );
    const w = await mountChat();
    await say(w, "¿Cuánto?");
    await vi.waitFor(() => expect(w.text()).toContain("Has llegado al límite de IA de este mes"));
    const notice = w.get("#chat-notice");
    expect(notice.attributes("role")).toBe("status");
    expect(notice.text()).toContain("hasta el 1 de enero de 2027");
    expect(input(w).attributes("disabled")).toBeDefined();
    expect(sendButton(w).attributes("aria-disabled")).toBe("true");
    expect(input(w).attributes("aria-describedby")).toContain("chat-notice");
    expect((input(w).element as HTMLInputElement).value).toBe("¿Cuánto?");
    expect(input(w).attributes("placeholder")).toBe(
      "Asistente en pausa hasta el 1 de enero de 2027",
    );
    expect(notice.get("a").attributes("href")).toBe("/documentos");
    expect(w.text()).not.toContain("tope");
  });

  it("CA-CH-08: con el límite «Nueva conversación» sigue activo req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValueOnce(answer("Hola"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    fetchMock.mockResolvedValueOnce(
      respondWith([["error", { code: "limit_reached", detail: "", period_end: PERIOD_END }]]),
    );
    await say(w, "otra");
    await vi.waitFor(() => expect(input(w).attributes("disabled")).toBeDefined());
    expect(buttonNamed(w, "Nueva conversación")!.attributes("aria-disabled")).toBeUndefined();
  });

  it("CA-CH-09: no disponible deja el campo activo y «Volver a intentarlo» reenvía sin duplicar req('RNF-08')", async () => {
    fetchMock
      .mockResolvedValueOnce(respondWith([["error", { code: "unavailable", detail: "" }]]))
      .mockResolvedValueOnce(answer("Ya estoy"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() =>
      expect(w.text()).toContain("El asistente no está disponible ahora mismo"),
    );
    expect(input(w).attributes("disabled")).toBeUndefined();
    expect(w.get("#chat-notice").classes()).toContain("bg-warning-bg");
    expect(log(w).text()).toContain("No se ha podido responder a este mensaje.");

    await buttonNamed(w, "Volver a intentarlo")!.trigger("click");
    await vi.waitFor(() => expect(log(w).text()).toContain("Ya estoy"));
    expect(log(w).findAll("[data-role='user']")).toHaveLength(1);
    expect(log(w).text()).not.toContain("No se ha podido responder");
    expect(w.find("#chat-notice").exists()).toBe(false);
    expect(document.activeElement).toBe(input(w).element);
  });

  it("CA-CH-11: sin conexión avisa y no pierde nada req('RNF-08')", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(w.text()).toContain("No hay conexión"));
    expect(w.text()).toContain("No se ha enviado nada. Inténtalo cuando vuelva.");
    expect(log(w).text()).toContain("hola");
    expect(input(w).attributes("disabled")).toBeUndefined();
  });

  it("CA-CH-12: la conversación caducada avisa y devuelve el texto al campo req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValueOnce(answer("Hola"));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    fetchMock.mockResolvedValueOnce(problem(404, "conversacion-no-encontrada"));
    await say(w, "dos");
    await vi.waitFor(() =>
      expect(w.text()).toContain(
        "La conversación anterior ya no está disponible. Empezamos una nueva.",
      ),
    );
    expect((input(w).element as HTMLInputElement).value).toBe("dos");
    // Puede que se haya borrado en otro sitio: no queda nada de ella.
    expect(log(w).text()).not.toContain("uno");
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
  });

  it("429: avisa, devuelve el texto al campo y no lo bloquea req('RNF-16')", async () => {
    fetchMock.mockResolvedValueOnce(problem(429, "demasiadas-peticiones", { "Retry-After": "30" }));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() =>
      expect(w.text()).toContain("Espera un momento antes de enviar otro mensaje"),
    );
    expect(w.text()).toContain("vuelve a enviarlo en 30 s.");
    expect((input(w).element as HTMLInputElement).value).toBe("hola");
    expect(input(w).attributes("disabled")).toBeUndefined();
    expect(log(w).text()).not.toContain("hola");
  });

  it("CA-CH-13: la suscripción terminada deshabilita el campo con su motivo req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(problem(403, "suscripcion-inactiva"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(w.text()).toContain("Tu suscripción ha terminado"));
    expect(w.text()).toContain("Puedes ver tus documentos, pero no usar el asistente.");
    expect(input(w).attributes("disabled")).toBeDefined();
  });

  it("CA-CH-14: un código conocido nunca enseña el detalle del servidor req('RNF-08')", async () => {
    fetchMock.mockResolvedValue(
      respondWith([["error", { code: "unavailable", detail: "Traceback interno" }]]),
    );
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(w.find("#chat-notice").exists()).toBe(true));
    expect(w.html()).not.toContain("Traceback interno");
  });

  it("CA-CH-41: con el asistente caído el resto de la pantalla sigue en pie req('RNF-08')", async () => {
    fetchMock.mockResolvedValue(problem(503, "error-interno"));
    const w = await mountChat();
    await say(w, "hola");
    await vi.waitFor(() => expect(w.find("#chat-notice").exists()).toBe(true));
    // Se puede volver a escribir.
    expect(input(w).attributes("disabled")).toBeUndefined();
  });
});

describe("chat: aviso de IA (docs/11 §4.1)", () => {
  async function mountPending() {
    const w = await mountChat();
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    return w;
  }

  it("bajo el campo dice siempre que responde una IA req('RNF-01')", async () => {
    const w = await mountChat();
    expect(w.text()).toContain("Responde una IA. Revisa lo importante.");
  });

  it("sin aceptarlo no se envía nada y lo escrito sigue en el campo req('RNF-01')", async () => {
    const w = await mountPending();
    await say(w, "¿Cuánto me debe Ana?");
    const notice = useAiNoticeStore();
    expect(notice.asking).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    await notice.decline();
    await flushPromises();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(input(w).element.value).toBe("¿Cuánto me debe Ana?");
    expect(useChatStore().messages).toEqual([]);
  });

  it("al aceptarlo se envía lo que se había escrito req('RNF-01')", async () => {
    fetchMock.mockImplementation((req: Request) =>
      Promise.resolve(
        new URL(req.url).pathname === "/api/chat" ? answer("Hola") : Response.json(testUser()),
      ),
    );
    const w = await mountPending();
    await say(w, "hola");
    await useAiNoticeStore().accept();
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    expect(input(w).element.value).toBe("");
  });
});

describe("chat: aviso de uso", () => {
  const usage = (percent: number) => ({
    percent_used: percent,
    near_limit: percent >= 80,
    limit_reached: percent >= 100,
    period_end: PERIOD_END,
  });

  it("CA-CH-15: al 79 % no avisa; al 80 % y al 99 % sí, con porcentaje y fecha req('RF-UC-01')", async () => {
    fetchMock
      .mockResolvedValueOnce(answer("a", [["usage", usage(79)]]))
      .mockResolvedValueOnce(answer("b", [["usage", usage(80)]]));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("a"));
    expect(w.find("#chat-notice").exists()).toBe(false);
    await say(w, "dos");
    await vi.waitFor(() => expect(w.find("#chat-notice").exists()).toBe(true));
    expect(w.get("#chat-notice").text()).toContain("Has usado el 80 % de tu IA de este mes");
    expect(w.get("#chat-notice").text()).toContain("Se renueva el 1 de enero de 2027.");
    expect(w.get("#chat-notice").attributes("role")).toBe("status");
    // Es un aviso, no la pantalla de consumo.
    expect(w.find("progress, [role='progressbar']").exists()).toBe(false);
  });

  it("CA-CH-15: al 100 % se ve el límite y no el aviso de uso req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(answer("a", [["usage", usage(100)]]));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(w.text()).toContain("Has llegado al límite de IA de este mes"));
    expect(w.text()).not.toContain("Has usado el");
  });

  it("CA-CH-16: cerrar el aviso devuelve el foco al campo y no reaparece req('RF-UC-01')", async () => {
    fetchMock
      .mockResolvedValueOnce(answer("a", [["usage", usage(85)]]))
      .mockResolvedValueOnce(answer("b", [["usage", usage(90)]]));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(w.find("#chat-notice").exists()).toBe(true));
    await w.get("#chat-notice button").trigger("click");
    expect(w.find("#chat-notice").exists()).toBe(false);
    expect(document.activeElement).toBe(input(w).element);
    await say(w, "dos");
    await vi.waitFor(() => expect(log(w).text()).toContain("b"));
    expect(w.find("#chat-notice").exists()).toBe(false);
  });

  it("el aviso de uso se oculta con el teclado abierto y vuelve al cerrarlo req('RF-UC-01')", async () => {
    const original = window.innerHeight;
    fetchMock.mockResolvedValue(answer("a", [["usage", usage(85)]]));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(w.find("#chat-notice").exists()).toBe(true));
    window.innerHeight = 300;
    window.dispatchEvent(new Event("resize"));
    await flushPromises();
    expect(w.find("#chat-notice").exists()).toBe(false);
    window.innerHeight = original;
    window.dispatchEvent(new Event("resize"));
    await flushPromises();
    expect(w.find("#chat-notice").exists()).toBe(true);
  });
});

describe("chat: conversación continua", () => {
  it("CA-CH-19: al recargar, un mensaje sin respuesta se puede reintentar req('RF-CO-01')", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const first = await mountChat();
    await say(first, "hola");
    await vi.waitFor(() => expect(first.text()).toContain("No hay conexión"));
    wrapper?.unmount();

    fetchMock.mockResolvedValueOnce(answer("Aquí"));
    const w = await mountChat();
    expect(log(w).text()).toContain("hola");
    expect(w.find("#chat-notice").exists()).toBe(false);
    expect(log(w).text()).toContain("No se ha podido responder a este mensaje.");
    await buttonNamed(w, "Volver a intentarlo")!.trigger("click");
    await vi.waitFor(() => expect(log(w).text()).toContain("Aquí"));
    expect(log(w).findAll("[data-role='user']")).toHaveLength(1);
  });

  it("CA-CH-21: «Nueva conversación» vacía todo, muestra la banda y «Deshacer» la recupera req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValueOnce(answer("Hola"));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    await buttonNamed(w, "Nueva conversación")!.trigger("click");

    expect(log(w).findAll("li")).toHaveLength(0);
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
    expect(document.activeElement).toBe(input(w).element);
    expect(w.text()).toContain("Conversación nueva. La anterior ya no se muestra.");
    expect(w.text()).toContain("Escribe lo que necesitas.");
    expect(buttonNamed(w, "Nueva conversación")).toBeUndefined();

    await buttonNamed(w, "Deshacer")!.trigger("click");
    expect(log(w).text()).toContain("Hola");
    expect(w.text()).not.toContain("Conversación nueva. La anterior");
    expect(status(w).text()).toBe("Conversación recuperada.");
  });

  it("CA-CH-21: enviar un mensaje retira la banda y no manda el id anterior req('RF-CO-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(answer("Hola")));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    await buttonNamed(w, "Nueva conversación")!.trigger("click");
    await say(w, "dos");
    await vi.waitFor(() => expect(log(w).text()).toContain("dos"));
    expect(w.text()).not.toContain("Conversación nueva. La anterior");
    const body = await (fetchMock.mock.calls[1]![0] as Request).clone().json();
    expect(body).toEqual({ message: "dos" });
  });

  it("«Nueva conversación» abrevia a «+ Nueva» en pantallas estrechas sin perder su nombre accesible req('RNF-10')", async () => {
    fetchMock.mockResolvedValueOnce(answer("Hola"));
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    const button = buttonNamed(w, "Nueva conversación")!;
    expect(button.get("[aria-hidden='true']").text()).toBe("+ Nueva");
    expect(button.get(".sr-only").text()).toBe("Nueva conversación");
    expect(button.classes()).toContain("min-h-11");
  });

  it("al cerrar sesión no queda nada guardado req('RNF-08')", async () => {
    fetchMock.mockImplementation((req: Request) =>
      Promise.resolve(
        new URL(req.url).pathname === "/api/chat"
          ? answer("Hola")
          : new Response(null, { status: 204 }),
      ),
    );
    const w = await mountChat();
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    expect(sessionStorage.getItem("kapataz.chat")).not.toBeNull();
    await useSessionStore().logout();
    await flushPromises();
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
    expect(useChatStore().messages).toEqual([]);
  });
});

describe("chat: desplazamiento", () => {
  function fakeScroll(w: VueWrapper, top: number) {
    const main = w.get("main").element as HTMLElement;
    let current = top;
    Object.defineProperty(main, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(main, "clientHeight", { value: 400, configurable: true });
    Object.defineProperty(main, "scrollTop", {
      get: () => current,
      set: (v: number) => {
        current = v;
      },
      configurable: true,
    });
    return { main, top: () => current, set: (v: number) => (current = v) };
  }

  it("CA-CH-40: leyendo arriba no se mueve el scroll y aparece «Ir al final»; abajo, sigue el final req('RNF-10')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(answer("Hola")));
    const w = await mountChat();
    const scroll = fakeScroll(w, 600);
    scroll.main.dispatchEvent(new Event("scroll"));
    await say(w, "uno");
    await vi.waitFor(() => expect(log(w).text()).toContain("Hola"));
    // Estaba abajo: sigue el final.
    expect(scroll.top()).toBe(1000);
    expect(buttonNamed(w, "Ir al final")).toBeUndefined();

    // Sube a leer: la respuesta siguiente no lo mueve.
    scroll.set(100);
    scroll.main.dispatchEvent(new Event("scroll"));
    await flushPromises();
    const stream = chatStream();
    fetchMock.mockResolvedValueOnce(stream.response());
    await input(w).setValue("dos");
    await w.get("form").trigger("submit");
    await flushPromises();
    // Al enviar un mensaje propio siempre se baja.
    expect(scroll.top()).toBe(1000);
    scroll.set(100);
    scroll.main.dispatchEvent(new Event("scroll"));
    stream.send("token", { text: "Más texto" });
    await vi.waitFor(() => expect(live(w).text()).toBe("Más texto"));
    expect(scroll.top()).toBe(100);
    const toEnd = buttonNamed(w, "Ir al final")!;
    expect(toEnd.attributes("aria-label")).toBe("Ir al final de la conversación");
    await toEnd.trigger("click");
    expect(scroll.top()).toBe(1000);
    expect(buttonNamed(w, "Ir al final")).toBeUndefined();
    stream.send("done");
    stream.close();
    await flushPromises();
  });
});

describe("propuesta del asistente en el chat", () => {
  // La caducidad se mira con el reloj del navegador: una hora de margen.
  const alive = () => ({ expires_at: new Date(Date.now() + 3_600_000).toISOString() });
  const turn = (text: string, over: Parameters<typeof proposal>[0] = {}) =>
    respondWith([
      ["conversation", { conversation_id: CONV_ID }],
      ["proposal", proposal({ ...alive(), ...over })],
      ...(text ? [["token", { text }] as [string, unknown]] : []),
      ["done"],
    ]);
  const card = (w: VueWrapper) => w.get("[data-testid='proposal-card']");

  it("CA-PR-70: se pinta la carga firmada aunque el texto diga otra cosa req('RF-PR-03') req('RN-02')", async () => {
    fetchMock.mockResolvedValue(turn("He creado el presupuesto de Luis por 9.999,00 €."));
    const w = await mountChat();
    await say(w, "presupuesto para Ana Gil, tres puntos de luz");
    expect(card(w).text()).toContain("Crear presupuesto para Ana Gil");
    expect(card(w).text()).toContain("Mediana de 12 facturas");
    expect(card(w).text()).not.toContain("Luis");
    expect(card(w).text()).not.toContain("9.999");
    // Fuera de la burbuja del asistente, en el mismo mensaje.
    expect(w.find("[data-role='assistant'] [data-testid='proposal-card']").exists()).toBe(false);
  });

  it("CA-PR-75: un solo aviso en la región de estado y el foco sigue en el campo req('RNF-05')", async () => {
    fetchMock.mockResolvedValue(turn("Lista."));
    const w = await mountChat();
    input(w).element.focus();
    await say(w, "presupuesto");
    expect(status(w).text()).toBe("Hay una propuesta pendiente de confirmar.");
    expect(document.activeElement).toBe(input(w).element);
  });

  it("sin texto del asistente no hay burbuja vacía req('RF-PR-03')", async () => {
    fetchMock.mockResolvedValue(turn(""));
    const w = await mountChat();
    await say(w, "presupuesto");
    expect(w.findAll("[data-role='assistant']")).toHaveLength(0);
    expect(card(w).text()).toContain("Crear presupuesto para Ana Gil");
  });

  it("CA-PR-77, CA-PR-85: con la IA agotada se confirma y se anuncia req('RN-04') req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValueOnce(
      respondWith([
        ["conversation", { conversation_id: CONV_ID }],
        ["proposal", proposal(alive())],
        ["token", { text: "Lista." }],
        [
          "usage",
          { percent_used: 100, near_limit: true, limit_reached: true, period_end: PERIOD_END },
        ],
        ["done"],
      ]),
    );
    const result = {
      kind: "quote",
      id: DOC_ID,
      number: "P-2026-0015",
      exists: true,
      invoice_id: null,
    } as const;
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(proposal({ status: "executed", result })), {
        headers: { "content-type": "application/json" },
      }),
    );
    const w = await mountChat();
    await say(w, "presupuesto");
    expect(input(w).attributes("disabled")).toBeDefined();
    await buttonNamed(w, "Confirmar")!.trigger("click");
    await flushPromises();
    expect(card(w).text()).toContain("Presupuesto P-2026-0015 creado como borrador");
    expect(status(w).text()).toBe("Presupuesto P-2026-0015 creado como borrador.");
  });

  it("CA-PR-83: al recargar, la tarjeta vuelve desde el servidor req('RN-04')", async () => {
    fetchMock.mockResolvedValueOnce(turn("Lista."));
    const first = await mountChat();
    await say(first, "presupuesto");
    first.unmount();
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify(proposal({ ...alive(), quote: proposedQuote({ title: "Del servidor" }) })),
        { headers: { "content-type": "application/json" } },
      ),
    );
    const w = await mountChat();
    const request = fetchMock.mock.calls[1]![0] as Request;
    expect(new URL(request.url).pathname).toBe(`/api/pending-actions/${PROPOSAL_ID}`);
    expect(card(w).text()).toContain("Del servidor");
    expect(status(w).text()).toBe("");
  });
});

describe("chat: adjuntar un documento", () => {
  const attach = (w: VueWrapper) => w.find('[data-testid="attach-button"]');

  it("no se ofrece sin suscripción, se sepa por el chat o por otra pantalla req('RN-12')", async () => {
    const w = await mountChat();
    expect(attach(w).exists()).toBe(true);
    useQuotesStore().readOnly = true;
    await flushPromises();
    expect(attach(w).exists()).toBe(false);
    useQuotesStore().readOnly = false;
    useChatStore().problem = "subscription";
    await flushPromises();
    expect(attach(w).exists()).toBe(false);
  });

  it("lo que estaba a medio escribir sigue al volver, pero no tras cerrar sesión req('RF-CO-01') req('RNF-08')", async () => {
    const w = await mountChat();
    await input(w).setValue("Hazme un presupuesto");
    w.unmount();
    const chat = useChatStore();
    expect(chat.draftToRestore).toBe("Hazme un presupuesto");
    wrapper = mount(ChatView, {
      attachTo: document.body,
      global: {
        plugins: [
          createRouter({
            history: createMemoryHistory(),
            routes: [
              { path: "/", component: ChatView },
              {
                path: "/conversaciones",
                name: "conversations",
                component: { template: "<div />" },
              },
              { path: "/facturas", name: "invoices", component: { template: "<div />" } },
              { path: "/documentos", name: "documents", component: { template: "<div />" } },
            ],
          }),
        ],
      },
    });
    await flushPromises();
    expect((input(wrapper).element as HTMLInputElement).value).toBe("Hazme un presupuesto");
    useSessionStore().user = null;
    wrapper.unmount();
    wrapper = null;
    expect(chat.draftToRestore).toBeNull();
  });
});
