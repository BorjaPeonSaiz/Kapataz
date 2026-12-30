import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import {
  CONV_ID,
  DOC_ID,
  PERIOD_END,
  PROPOSAL_ID,
  chatStream,
  entity,
  problem,
  proposal,
  step,
} from "@/features/chat/testing";
import { useChatStore } from "./chat";
import { useSessionStore } from "./session";
import { hasUnsavedWork } from "@/lib/unsavedWork";
import { testUser } from "@/test/user";

const USER = testUser();
const usage = (percent: number, over: Record<string, unknown> = {}) => ({
  percent_used: percent,
  near_limit: percent >= 80,
  limit_reached: percent >= 100,
  period_end: PERIOD_END,
  ...over,
});

/** Cuerpo del n-ésimo POST /api/chat. */
async function bodyOf(n: number) {
  return (fetchMock.mock.calls[n]![0] as Request).clone().json();
}

/** Responde con un flujo ya terminado: los eventos que se indican, en orden. */
function reply(events: Array<[string, unknown?]>) {
  const stream = chatStream();
  for (const [event, data] of events) stream.send(event, data);
  stream.close();
  return stream.response();
}

const ok = (text = "Hola") =>
  reply([["conversation", { conversation_id: CONV_ID }], ["token", { text }], ["done"]]);

/** Deja que el flujo procese lo enviado sin avanzar el reloj simulado. */
async function settle() {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
}

function setup() {
  setActivePinia(createPinia());
  useSessionStore().user = USER;
  return useChatStore();
}

beforeEach(() => {
  fetchMock.mockReset();
  sessionStorage.clear();
  localStorage.clear();
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("turno del chat", () => {
  it("con la respuesta en camino, una versión nueva pregunta antes, desde cualquier pantalla req('RF-MO-04')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    expect(hasUnsavedWork()).toBe(false);
    const turn = chat.send("¿Cuánto me deben?");
    expect(hasUnsavedWork()).toBe(true);
    stream.send("done");
    stream.close();
    await turn;
    expect(hasUnsavedWork()).toBe(false);
  });

  it("CA-CH-02/04: tool, step, token, sources, usage y done dejan la respuesta con sus fuentes y su panel req('RF-CO-03')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("¿Cuánto facturé?");

    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("tool", { tool: "total_facturado" });
    await vi.waitFor(() => expect(chat.activeTool).toBe("total_facturado"));
    expect(chat.firstTool).toBe("total_facturado");
    expect(chat.messages).toHaveLength(1);

    stream.send("step", step({ tool: "total_facturado" }));
    stream.send("token", { text: "Has " });
    await vi.waitFor(() => expect(chat.pending).toBe("Has "));
    // El primer texto retira la frase de «Consultando…».
    expect(chat.activeTool).toBeNull();
    stream.send("token", { text: "facturado 100 €." });
    const source = entity();
    stream.send("sources", { sources: [source], truncated: true });
    stream.send("usage", usage(10));
    stream.send("done");
    stream.close();
    await sent;

    expect(chat.sending).toBe(false);
    const answer = chat.messages[1]!;
    expect(answer).toMatchObject({
      role: "assistant",
      text: "Has facturado 100 €.",
      hadDetail: true,
      sourcesTruncated: true,
    });
    expect(answer.sources).toEqual([source]);
    expect(answer.steps).toHaveLength(1);
    expect(chat.conversationId).toBe(CONV_ID);
  });

  it("una segunda herramienta cambia la frase; la primera es la que se anuncia req('RNF-04')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("hola");
    stream.send("tool", { tool: "buscar_clientes" });
    await vi.waitFor(() => expect(chat.activeTool).toBe("buscar_clientes"));
    stream.send("tool", { tool: "total_facturado" });
    await vi.waitFor(() => expect(chat.activeTool).toBe("total_facturado"));
    expect(chat.firstTool).toBe("buscar_clientes");
    stream.send("done");
    stream.close();
    await sent;
  });

  it("CA-CH-18: el primer mensaje no envía conversation_id y el segundo sí req('RF-CO-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("uno");
    await chat.send("dos");
    expect(await bodyOf(0)).toEqual({ message: "uno" });
    expect(await bodyOf(1)).toEqual({ message: "dos", conversation_id: CONV_ID });
  });

  it("los pasos de herramientas de propuesta no abren panel req('RF-CO-07')", async () => {
    fetchMock.mockResolvedValue(
      reply([["step", step({ tool: "proponer_factura" })], ["token", { text: "Listo" }], ["done"]]),
    );
    const chat = setup();
    await chat.send("hola");
    expect(chat.messages[1]!.hadDetail).toBeUndefined();
    expect(chat.messages[1]!.steps).toBeUndefined();
  });

  it("CA-CH-05: con 10 s sin eventos el turno es lento y el siguiente evento lo quita req('RNF-04')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("hola");
    stream.send("conversation", { conversation_id: CONV_ID });
    await settle();
    expect(chat.conversationId).toBe(CONV_ID);
    expect(chat.slow).toBe(false);
    vi.advanceTimersByTime(9_999);
    expect(chat.slow).toBe(false);
    vi.advanceTimersByTime(1);
    expect(chat.slow).toBe(true);
    stream.send("token", { text: "ya" });
    await settle();
    expect(chat.slow).toBe(false);
    stream.send("done");
    stream.close();
    await sent;
    vi.advanceTimersByTime(60_000);
    expect(chat.slow).toBe(false);
  });

  it("CA-CH-06: durante el turno no se envía otro mensaje req('RF-CO-01')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("uno");
    await vi.waitFor(() => expect(chat.sending).toBe(true));
    await chat.send("dos");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(chat.messages).toHaveLength(1);
    stream.send("done");
    stream.close();
    await sent;
  });
});

describe("errores del chat", () => {
  it("CA-CH-08: el límite alcanzado bloquea el campo y devuelve el texto req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(
      reply([["error", { code: "limit_reached", detail: "tope", period_end: PERIOD_END }]]),
    );
    const chat = setup();
    await chat.send("¿Cuánto?");
    expect(chat.problem).toBe("limit");
    expect(chat.limitEnd).toBe(PERIOD_END);
    expect(chat.blocked).toBe(true);
    expect(chat.messages).toEqual([]);
    expect(chat.draftToRestore).toBe("¿Cuánto?");
    await chat.send("otra");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("CA-CH-09: no disponible deja el campo activo y «Volver a intentarlo» no duplica la burbuja req('RNF-08')", async () => {
    fetchMock
      .mockResolvedValueOnce(reply([["error", { code: "unavailable", detail: "" }]]))
      .mockResolvedValueOnce(ok("Aquí estoy"));
    const chat = setup();
    await chat.send("hola");
    expect(chat.problem).toBe("unavailable");
    expect(chat.blocked).toBe(false);
    expect(chat.unansweredId).toBe(chat.messages[0]!.id);

    await chat.retry();
    expect(chat.problem).toBeNull();
    expect(chat.messages.map((m) => [m.role, m.text])).toEqual([
      ["user", "hola"],
      ["assistant", "Aquí estoy"],
    ]);
    expect(await bodyOf(1)).toMatchObject({ message: "hola" });
  });

  it("un 5xx es «no disponible» y un 4xx inesperado es «otro» req('RNF-08')", async () => {
    fetchMock.mockResolvedValueOnce(problem(503, "error-interno"));
    const chat = setup();
    await chat.send("a");
    expect(chat.problem).toBe("unavailable");
    fetchMock.mockResolvedValueOnce(problem(400, "peticion-no-valida"));
    await chat.send("b");
    expect(chat.problem).toBe("other");
    expect(chat.blocked).toBe(false);
  });

  it("CA-CH-10: un corte con texto parcial deja la respuesta fallida, sin fuentes ni panel req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValue(
      reply([
        ["step", step()],
        ["token", { text: "Tienes tres" }],
        ["sources", { sources: [entity()], truncated: false }],
        ["error", { code: "unavailable", detail: "" }],
      ]),
    );
    const chat = setup();
    await chat.send("hola");
    expect(chat.messages[1]).toMatchObject({ text: "Tienes tres", failed: true });
    expect(chat.messages[1]!.sources).toBeUndefined();
    expect(chat.messages[1]!.steps).toBeUndefined();
    expect(chat.messages[1]!.hadDetail).toBeUndefined();

    // Reintentar sustituye la respuesta cortada, no la apila.
    fetchMock.mockResolvedValueOnce(ok("Completa"));
    await chat.retry();
    expect(chat.messages.map((m) => m.text)).toEqual(["hola", "Completa"]);
  });

  it("un flujo que se cierra sin done es una respuesta cortada req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValue(reply([["token", { text: "Medio" }]]));
    const chat = setup();
    await chat.send("hola");
    expect(chat.problem).toBe("unavailable");
    expect(chat.messages[1]).toMatchObject({ text: "Medio", failed: true });
  });

  it("CA-CH-11: sin red no se ha enviado nada y el mensaje queda para reintentar req('RNF-08')", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const chat = setup();
    await chat.send("hola");
    expect(chat.problem).toBe("offline");
    expect(chat.blocked).toBe(false);
    expect(chat.unansweredId).toBe(chat.messages[0]!.id);
  });

  it("una caída a mitad del flujo no se anuncia como falta de conexión req('RNF-08')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("hola");
    stream.send("conversation", { conversation_id: CONV_ID });
    await vi.waitFor(() => expect(chat.conversationId).toBe(CONV_ID));
    stream.fail(new TypeError("network error"));
    await sent;
    expect(chat.problem).toBe("unavailable");
  });

  it("CA-CH-12: una conversación caducada se olvida y el texto vuelve al campo req('RF-CO-01')", async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("uno");
    fetchMock.mockResolvedValueOnce(problem(404, "conversacion-no-encontrada"));
    await chat.send("dos");
    expect(chat.problem).toBe("gone");
    expect(chat.conversationId).toBeNull();
    expect(chat.draftToRestore).toBe("dos");
    // Puede que se haya borrado en otro sitio: no queda nada de ella.
    expect(chat.messages).toEqual([]);
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
  });

  it("429: el texto vuelve al campo, sin bloquear, con el Retry-After req('RNF-16')", async () => {
    fetchMock.mockResolvedValueOnce(problem(429, "demasiadas-peticiones", { "Retry-After": "12" }));
    const chat = setup();
    await chat.send("hola");
    expect(chat.problem).toBe("busy");
    expect(chat.retryAfter).toBe(12);
    expect(chat.blocked).toBe(false);
    expect(chat.draftToRestore).toBe("hola");
    expect(chat.messages).toEqual([]);
    // Pasado el tiempo se puede volver a enviar y el aviso se retira.
    fetchMock.mockImplementationOnce(() => Promise.resolve(ok()));
    await chat.send("hola");
    expect(chat.problem).toBeNull();
    expect(chat.retryAfter).toBeNull();
    expect(chat.messages.map((m) => m.text)).toEqual(["hola", "Hola"]);
  });

  it("429 sin Retry-After válido: sin cifra, y un 429 de otro tipo sigue siendo «other» req('RNF-16')", async () => {
    fetchMock.mockResolvedValueOnce(problem(429, "demasiadas-peticiones", { "Retry-After": "x" }));
    const chat = setup();
    await chat.send("uno");
    expect(chat.problem).toBe("busy");
    expect(chat.retryAfter).toBeNull();
    fetchMock.mockResolvedValueOnce(problem(429, "otra-cosa"));
    await chat.send("dos");
    expect(chat.problem).toBe("other");
  });

  it("CA-CH-13: la suscripción terminada bloquea el campo req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(problem(403, "suscripcion-inactiva"));
    const chat = setup();
    await chat.send("hola");
    expect(chat.problem).toBe("subscription");
    expect(chat.blocked).toBe(true);
  });

  it("CA-CH-14: un código desconocido conserva el detalle del servidor; uno conocido, no req('RF-CO-01')", async () => {
    fetchMock.mockResolvedValueOnce(
      reply([["error", { code: "nuevo", detail: "texto del servidor" }]]),
    );
    const chat = setup();
    await chat.send("a");
    expect(chat.problem).toBe("other");
    expect(chat.problemDetail).toBe("texto del servidor");
    fetchMock.mockResolvedValueOnce(reply([["error", { code: "other", detail: "no se muestra" }]]));
    await chat.send("b");
    expect(chat.problemDetail).toBe("");
  });

  it("un 401 cierra la sesión y no deja nada del chat guardado req('RNF-08')", async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("uno");
    expect(sessionStorage.getItem("kapataz.chat")).not.toBeNull();
    fetchMock.mockResolvedValueOnce(problem(401, "no-autenticado"));
    await chat.send("dos");
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
    expect(chat.messages).toEqual([]);
    expect(useSessionStore().user).toBeNull();
  });
});

/** Un flujo que se corta de verdad cuando se aborta la petición. */
function abortable() {
  const stream = chatStream();
  fetchMock.mockImplementationOnce((request: Request) => {
    request.signal.addEventListener("abort", () => stream.fail(new DOMException("", "AbortError")));
    return Promise.resolve(stream.response());
  });
  return stream;
}

describe("«Parar» (docs/11 §13.1)", () => {
  it("guarda lo recibido como interrumpido, sin error, y sigue así al recargar req('RF-CO-01')", async () => {
    const stream = abortable();
    const chat = setup();
    const turn = chat.send("¿Cuánto facturé?");
    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("token", { text: "Has facturado" });
    await vi.waitFor(() => expect(chat.pending).toBe("Has facturado"));
    chat.stop();
    await turn;
    expect(chat.sending).toBe(false);
    expect(chat.problem).toBeNull();
    expect(chat.messages.at(-1)).toMatchObject({ text: "Has facturado", stopped: true });
    const again = setup();
    again.restore();
    expect(again.messages.at(-1)).toMatchObject({ text: "Has facturado", stopped: true });
    expect(again.conversationId).toBe(CONV_ID);
  });

  it("antes de la primera palabra también lo dice, y se puede seguir req('RF-CO-01')", async () => {
    fetchMock.mockImplementationOnce(
      (request: Request) =>
        new Promise((_, reject) =>
          request.signal.addEventListener("abort", () =>
            reject(new DOMException("", "AbortError")),
          ),
        ),
    );
    const chat = setup();
    const turn = chat.send("hola");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    vi.useFakeTimers();
    chat.stop();
    vi.advanceTimersByTime(2_000);
    vi.useRealTimers();
    await turn;
    expect(chat.problem).toBeNull();
    expect(chat.messages.at(-1)).toMatchObject({ role: "assistant", text: "", stopped: true });
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("otra");
    expect(chat.messages.at(-1)).toMatchObject({ text: "Hola" });
    expect(chat.messages.at(-1)!.stopped).toBeUndefined();
  });
});

describe("«Parar» al empezar una conversación", () => {
  it("espera a saber cuál es, para que el siguiente mensaje siga en ella req('RF-CO-01')", async () => {
    const stream = abortable();
    const chat = setup();
    const turn = chat.send("hola");
    await settle();
    chat.stop();
    expect(chat.stopping).toBe(true);
    expect(chat.sending).toBe(true);
    stream.send("conversation", { conversation_id: CONV_ID });
    await turn;
    expect(chat.stopping).toBe(false);
    expect(chat.conversationId).toBe(CONV_ID);
    expect(chat.messages.at(-1)).toMatchObject({ stopped: true });
  });
});

describe("volver a una conversación (docs/11 §13.1)", () => {
  const OTHER = "c1c1c1c1-c1c1-4c1c-8c1c-c1c1c1c1c1c1";
  const stored = (over: Record<string, unknown> = {}) =>
    new Response(
      JSON.stringify({
        id: OTHER,
        truncated: false,
        messages: [
          { role: "user", text: "¿Cuánto me deben?", proposal_id: null, had_detail: false },
          { role: "assistant", text: "Nada.", proposal_id: PROPOSAL_ID, had_detail: true },
        ],
        ...over,
      }),
      { status: 200, headers: { "content-type": "application/json" } },
    );

  it("trae los mensajes y el siguiente turno sigue en ella req('RF-CO-01')", async () => {
    const chat = setup();
    fetchMock.mockResolvedValueOnce(stored({ truncated: true }));
    expect(await chat.open(OTHER)).toBe("opened");
    expect(chat.messages.map((m) => m.text)).toEqual(["¿Cuánto me deben?", "Nada."]);
    expect(chat.messages[1]).toMatchObject({ reopened: true, proposalId: PROPOSAL_ID });
    expect(chat.truncated).toBe(true);
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("¿Y ahora?");
    expect(await bodyOf(1)).toMatchObject({ conversation_id: OTHER });
  });

  it("la que ya está abierta no se vuelve a pedir: perdería las fuentes req('RF-CO-03')", async () => {
    fetchMock.mockResolvedValueOnce(ok());
    const chat = setup();
    await chat.send("hola");
    expect(await chat.open(CONV_ID)).toBe("opened");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("si faltan mensajes, lo dice también al recargar y al deshacer, y los vuelve a pedir req('RF-CO-01')", async () => {
    const long = Array.from({ length: 60 }, (_, i) => ({
      role: i % 2 ? "assistant" : "user",
      text: `m${i}`,
      proposal_id: null,
      had_detail: false,
    }));
    fetchMock.mockImplementation(() => Promise.resolve(stored({ messages: long })));
    await setup().open(OTHER);
    // En la pestaña solo se guardan los últimos 50.
    const chat = setup();
    chat.restore();
    expect(chat.messages).toHaveLength(50);
    expect(chat.truncated).toBe(true);
    chat.startNew();
    expect(chat.truncated).toBe(false);
    chat.undoNew();
    expect(chat.truncated).toBe(true);
    // Sin red se queda con lo que tiene.
    fetchMock.mockRejectedValueOnce(new TypeError("red"));
    expect(await chat.open(OTHER)).toBe("opened");
    expect(chat.messages).toHaveLength(50);
    expect(await chat.open(OTHER)).toBe("opened");
    expect(chat.messages).toHaveLength(60);
    expect(chat.truncated).toBe(false);
  });

  it("si quien la pidió ya se ha ido, no cambia nada req('RNF-08')", async () => {
    const chat = setup();
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("hola");
    fetchMock.mockResolvedValueOnce(stored());
    const leaving = new AbortController();
    const opening = chat.open(OTHER, leaving.signal);
    leaving.abort();
    await opening;
    expect(chat.conversationId).toBe(CONV_ID);
  });

  it("borrada en otra pestaña, o mientras se abría, no queda en esta req('RNF-12')", async () => {
    const chat = setup();
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("hola");
    window.dispatchEvent(
      new StorageEvent("storage", { key: "kapataz.chat.deleted", newValue: CONV_ID }),
    );
    expect(chat.messages).toEqual([]);
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();

    fetchMock.mockResolvedValueOnce(stored());
    const opening = chat.open(OTHER);
    chat.forget(OTHER);
    expect(await opening).toBe("gone");
    expect(chat.messages).toEqual([]);
  });

  it("la de la cuenta no asoma en la demostración, ni al revés req('RF-CF-04')", async () => {
    fetchMock.mockResolvedValueOnce(ok());
    await setup().send("hola");
    const chat = setup();
    useSessionStore().user = testUser({ space: "demo" });
    chat.restore();
    expect(chat.messages).toEqual([]);
  });

  it("borrada con la respuesta en curso, lo que llegue no la vuelve a guardar req('RNF-12')", async () => {
    const chat = setup();
    const stream = abortable();
    const turn = chat.send("hola");
    stream.send("conversation", { conversation_id: CONV_ID });
    await vi.waitFor(() => expect(chat.conversationId).toBe(CONV_ID));
    chat.forget(CONV_ID);
    await turn;
    expect(chat.sending).toBe(false);
    expect(chat.messages).toEqual([]);
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
  });

  it("con una respuesta en curso, borrada o sin red, no toca la que hay req('RNF-08')", async () => {
    const chat = setup();
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("hola");
    fetchMock.mockRejectedValueOnce(new TypeError("red"));
    expect(await chat.open(OTHER)).toBe("offline");
    fetchMock.mockResolvedValueOnce(problem(404, "conversacion-no-encontrada"));
    expect(await chat.open(OTHER)).toBe("gone");
    const stream = abortable();
    const turn = chat.send("otra");
    expect(await chat.open(OTHER)).toBe("busy");
    chat.stop();
    await turn;
    expect(stream).toBeDefined();
    expect(chat.conversationId).toBe(CONV_ID);
  });

  it("al borrarla no queda nada en la pestaña, tampoco para deshacer req('RNF-08')", async () => {
    const chat = setup();
    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("hola");
    chat.forget(OTHER);
    expect(chat.messages).toHaveLength(2);
    chat.forget(CONV_ID);
    expect(chat.messages).toEqual([]);
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();

    fetchMock.mockResolvedValueOnce(ok());
    await chat.send("hola");
    chat.startNew();
    chat.forget(CONV_ID);
    chat.undoNew();
    expect(chat.messages).toEqual([]);
  });
});

describe("aviso de uso", () => {
  async function turnWithUsage(chat: ReturnType<typeof useChatStore>, u: unknown) {
    fetchMock.mockResolvedValueOnce(reply([["token", { text: "ok" }], ["usage", u], ["done"]]));
    await chat.send("hola");
  }

  it("CA-CH-15: 79 no avisa; 80 y 99 sí; 100 es límite alcanzado req('RF-UC-01')", async () => {
    const chat = setup();
    await turnWithUsage(chat, usage(79));
    expect(chat.usageNotice).toBeNull();
    await turnWithUsage(chat, usage(80));
    expect(chat.usageNotice?.percent_used).toBe(80);
    await turnWithUsage(chat, usage(99));
    expect(chat.usageNotice?.percent_used).toBe(99);
    expect(chat.problem).toBeNull();
    await turnWithUsage(chat, usage(100));
    expect(chat.usageNotice).toBeNull();
    expect(chat.problem).toBe("limit");
    expect(chat.limitEnd).toBe(PERIOD_END);
  });

  it("R6-14: percent_used >= 100 sin limit_reached no deja el chat sin aviso req('RF-UC-02')", async () => {
    const chat = setup();
    await turnWithUsage(chat, { ...usage(100), limit_reached: false });
    // El aviso del 80 % cede el sitio al de límite alcanzado (diseño §5.1), no desaparece.
    expect(chat.usageNotice).toBeNull();
    expect(chat.problem).toBe("limit");
    expect(chat.blocked).toBe(true);
    expect(chat.limitEnd).toBe(PERIOD_END);
    await chat.send("otro");
    expect(chat.problem).toBe("limit");
    // Pasado de 100 por la petición que entró con margen.
    const over = setup();
    await turnWithUsage(over, { ...usage(103), limit_reached: false });
    expect(over.problem).toBe("limit");
  });

  it("CA-CH-16: cerrar el aviso lo recuerda por periodo, también tras recargar req('RF-UC-01')", async () => {
    const chat = setup();
    await turnWithUsage(chat, usage(85));
    chat.dismissUsageNotice();
    expect(chat.usageNotice).toBeNull();
    await turnWithUsage(chat, usage(90));
    expect(chat.usageNotice).toBeNull();

    // Otra carga de la página: el mismo periodo sigue cerrado; otro periodo, no.
    const reloaded = setup();
    await turnWithUsage(reloaded, usage(86));
    expect(reloaded.usageNotice).toBeNull();
    await turnWithUsage(reloaded, usage(86, { period_end: "2027-02-01T00:00:00Z" }));
    expect(reloaded.usageNotice?.period_end).toBe("2027-02-01T00:00:00Z");
  });

  it("sin evento usage no hay aviso ni fallo req('RF-UC-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");
    expect(chat.usageNotice).toBeNull();
    expect(chat.problem).toBeNull();
  });
});

describe("conversación guardada", () => {
  it("CA-CH-19: al recargar se restauran mensajes e id, sin los pasos del panel req('RF-CO-07')", async () => {
    fetchMock.mockResolvedValue(
      reply([
        ["conversation", { conversation_id: CONV_ID }],
        ["step", step({ arguments: { texto: "Reformas" } })],
        ["token", { text: "Hecho" }],
        [
          "sources",
          { sources: [entity({ kind: "document", id: DOC_ID, imported: true })], truncated: false },
        ],
        ["done"],
      ]),
    );
    setup();
    const first = useChatStore();
    await first.send("hola");
    // Lo que se escribe no incluye textos de búsqueda ni el nombre técnico de la herramienta.
    const raw = sessionStorage.getItem("kapataz.chat")!;
    expect(raw).not.toContain("Reformas");
    expect(raw).not.toContain("total_facturado");

    const reloaded = setup();
    reloaded.restore();
    expect(reloaded.conversationId).toBe(CONV_ID);
    expect(reloaded.messages.map((m) => m.text)).toEqual(["hola", "Hecho"]);
    expect(reloaded.messages[1]).toMatchObject({ hadDetail: true });
    expect(reloaded.messages[1]!.steps).toBeUndefined();
    expect(reloaded.messages[1]!.sources).toHaveLength(1);
  });

  it("CA-CH-19: un mensaje de usuario sin respuesta tras recargar queda para reintentar req('RF-CO-01')", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const chat = setup();
    await chat.send("hola");
    const reloaded = setup();
    reloaded.restore();
    expect(reloaded.unansweredId).toBe(reloaded.messages[0]!.id);
    fetchMock.mockImplementationOnce(() => Promise.resolve(ok()));
    await reloaded.retry();
    expect(reloaded.messages.map((m) => m.role)).toEqual(["user", "assistant"]);
  });

  it("solo se guardan los últimos 50 mensajes req('RF-CO-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    for (let i = 0; i < 27; i++) await chat.send(`m${i}`);
    expect(chat.messages).toHaveLength(54);
    const reloaded = setup();
    reloaded.restore();
    expect(reloaded.messages).toHaveLength(50);
    expect(reloaded.messages[49]!.text).toBe("Hola");
  });

  it("CA-CH-20: otra cuenta u otro esquema no restauran nada req('RNF-08')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");

    setActivePinia(createPinia());
    useSessionStore().user = { ...USER, user_id: "otra" };
    const other = useChatStore();
    other.restore();
    expect(other.messages).toEqual([]);

    const stored = JSON.parse(sessionStorage.getItem("kapataz.chat")!);
    sessionStorage.setItem("kapataz.chat", JSON.stringify({ ...stored, version: 99 }));
    const again = setup();
    again.restore();
    expect(again.messages).toEqual([]);
  });

  it("CA-CH-20: cerrar sesión borra lo guardado req('RNF-08')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");
    chat.reset();
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();
    expect(chat.messages).toEqual([]);
    expect(chat.conversationId).toBeNull();
  });

  it("CA-CH-22: con el almacenamiento bloqueado o lleno la conversación sigue en memoria req('RNF-08')", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("cuota", "QuotaExceededError");
    });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("bloqueado", "SecurityError");
    });
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("uno");
    await chat.send("dos");
    expect(chat.messages).toHaveLength(4);
    expect(chat.problem).toBeNull();
    expect(() => chat.restore()).not.toThrow();
  });
});

describe("nueva conversación", () => {
  it("CA-CH-21: vacía lista, almacenamiento e id; «Deshacer» lo recupera req('RF-CO-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");
    chat.startNew();
    expect(chat.messages).toEqual([]);
    expect(chat.conversationId).toBeNull();
    expect(chat.newState).toBe("fresh");
    expect(sessionStorage.getItem("kapataz.chat")).toBeNull();

    chat.undoNew();
    expect(chat.messages.map((m) => m.text)).toEqual(["hola", "Hola"]);
    expect(chat.conversationId).toBe(CONV_ID);
    expect(chat.newState).toBe("restored");
    expect(sessionStorage.getItem("kapataz.chat")).not.toBeNull();
  });

  it("CA-CH-21: el siguiente envío no manda conversation_id y retira la banda req('RF-CO-01')", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");
    chat.startNew();
    await chat.send("otra");
    expect(await bodyOf(1)).toEqual({ message: "otra" });
    expect(chat.newState).toBeNull();
    chat.undoNew();
    expect(chat.messages.map((m) => m.text)).toEqual(["otra", "Hola"]);
  });

  it("CA-CH-06: no hay nueva conversación con el chat vacío ni durante un turno req('RF-CO-01')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    chat.startNew();
    expect(chat.newState).toBeNull();
    const sent = chat.send("hola");
    await vi.waitFor(() => expect(chat.sending).toBe(true));
    chat.startNew();
    expect(chat.messages).toHaveLength(1);
    stream.send("done");
    stream.close();
    await sent;
  });

  it("con el límite alcanzado sigue activo y el bloqueo se mantiene req('RF-UC-02')", async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(ok()));
    const chat = setup();
    await chat.send("hola");
    fetchMock.mockResolvedValueOnce(
      reply([["token", { text: "x" }], ["usage", usage(100)], ["done"]]),
    );
    await chat.send("otra");
    expect(chat.problem).toBe("limit");
    chat.startNew();
    expect(chat.messages).toEqual([]);
    expect(chat.problem).toBe("limit");
  });
});

describe("cierre de sesión con un turno en curso", () => {
  const STORAGE_KEY = "kapataz.chat";

  /** Un fetch que queda esperando y solo termina si se aborta su señal. */
  function hangingFetch() {
    fetchMock.mockImplementation(
      (req: Request) =>
        new Promise((_resolve, reject) => {
          req.signal.addEventListener("abort", () =>
            reject(new DOMException("Aborted", "AbortError")),
          );
        }),
    );
  }

  function expectEmpty(chat: ReturnType<typeof useChatStore>) {
    expect(chat.messages).toEqual([]);
    expect(chat.conversationId).toBeNull();
    expect(chat.pending).toBeNull();
    expect(chat.problem).toBeNull();
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
  }

  it("S6-R-03: logout antes del primer token aborta el fetch y no deja nada ni error req('RNF-08')", async () => {
    hangingFetch();
    const chat = setup();
    const sent = chat.send("hola");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const signal = (fetchMock.mock.calls[0]![0] as Request).signal;

    useSessionStore().clear();
    await sent;

    expect(signal.aborted).toBe(true);
    expectEmpty(chat);
    expect(chat.sending).toBe(false);
  });

  it("S6-R-03: si la respuesta llega después del logout se descarta req('RNF-08')", async () => {
    let release!: (r: Response) => void;
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => (release = resolve)));
    const chat = setup();
    const sent = chat.send("hola");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());

    useSessionStore().clear();
    release(ok());
    await sent;

    expectEmpty(chat);
  });

  it("S6-R-03: logout entre tokens corta el flujo aunque lleguen más eventos req('RNF-08')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("hola");
    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("token", { text: "Hola " });
    await vi.waitFor(() => expect(chat.pending).toBe("Hola "));

    useSessionStore().clear();
    expectEmpty(chat);
    // El servidor sigue enviando: nada de eso puede volver al store.
    try {
      stream.send("token", { text: "mundo" });
      stream.send("conversation", { conversation_id: CONV_ID });
    } catch {
      // El flujo ya está cancelado: también vale.
    }
    await sent;
    await settle();

    expectEmpty(chat);
    expect(chat.sending).toBe(false);
  });

  it("S6-R-03: logout justo antes de done no mete la respuesta ni guarda nada req('RNF-08')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("hola");
    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("token", { text: "Respuesta" });
    await vi.waitFor(() => expect(chat.pending).toBe("Respuesta"));

    useSessionStore().clear();
    try {
      stream.send("usage", usage(100));
      stream.send("done");
      stream.close();
    } catch {
      // Flujo cancelado.
    }
    await sent;
    await settle();

    expectEmpty(chat);
    expect(chat.usage).toBeNull();
    expect(chat.limitEnd).toBeNull();
  });

  it("S6-R-03: el usuario que entra después en la misma pestaña no ve nada del anterior req('RNF-08')", async () => {
    const stream = chatStream();
    fetchMock.mockResolvedValue(stream.response());
    const chat = setup();
    const sent = chat.send("secreto");
    stream.send("conversation", { conversation_id: CONV_ID });
    stream.send("token", { text: "Dato del anterior" });
    await vi.waitFor(() => expect(chat.pending).toBe("Dato del anterior"));

    const session = useSessionStore();
    session.clear();
    session.user = { ...USER, user_id: "u2" };
    try {
      stream.send("token", { text: " más" });
      stream.send("done");
      stream.close();
    } catch {
      // Flujo cancelado.
    }
    await sent;
    await settle();

    chat.restore();
    expectEmpty(chat);
    // Ni siquiera tras otro persist() de la nueva cuenta aparece algo del anterior.
    fetchMock.mockImplementation(() => Promise.resolve(ok("Hola nuevo")));
    await chat.send("mi pregunta");
    expect(chat.messages.map((m) => m.text)).toEqual(["mi pregunta", "Hola nuevo"]);
    expect(sessionStorage.getItem(STORAGE_KEY)).not.toContain("secreto");
    expect(sessionStorage.getItem(STORAGE_KEY)).not.toContain("Dato del anterior");
  });
});

describe("propuestas del asistente", () => {
  const start: [string, unknown?] = ["conversation", { conversation_id: CONV_ID }];
  const proposed: [string, unknown?] = ["proposal", proposal()];

  it("CA-PR-70: la propuesta queda con su mensaje, sin panel de pasos req('RF-PR-03')", async () => {
    fetchMock.mockResolvedValue(
      reply([
        start,
        ["tool", { tool: "proponer_presupuesto" }],
        proposed,
        ["token", { text: "Te la dejo." }],
        ["done"],
      ]),
    );
    const chat = setup();
    await chat.send("presupuesto para Ana Gil");
    expect(chat.messages.at(-1)).toMatchObject({ text: "Te la dejo.", proposalId: PROPOSAL_ID });
    expect(chat.messages.at(-1)!.steps).toBeUndefined();
    expect(chat.proposals[PROPOSAL_ID]).toEqual(proposal());
  });

  it("sin texto del asistente queda la tarjeta sola req('RF-PR-03')", async () => {
    fetchMock.mockResolvedValue(reply([start, proposed, ["done"]]));
    const chat = setup();
    await chat.send("presupuesto");
    expect(chat.messages.at(-1)).toMatchObject({ role: "assistant", proposalId: PROPOSAL_ID });
    expect(chat.unansweredId).toBeNull();
  });

  it("CA-PR-83: solo se guarda el identificador, nunca la carga ni el estado req('RNF-08')", async () => {
    fetchMock.mockResolvedValue(reply([start, proposed, ["token", { text: "Lista." }], ["done"]]));
    const chat = setup();
    await chat.send("presupuesto");
    const raw = sessionStorage.getItem("kapataz.chat")!;
    expect(raw).toContain(PROPOSAL_ID);
    for (const secret of ["Punto de luz", "45.00", "pending", "Crear presupuesto"]) {
      expect(raw).not.toContain(secret);
    }
    const again = setup();
    again.restore();
    expect(again.messages.at(-1)!.proposalId).toBe(PROPOSAL_ID);
    expect(again.proposals).toEqual({});
  });

  it("si el turno se corta, la propuesta se conserva también al reintentar req('RN-04')", async () => {
    fetchMock
      .mockResolvedValueOnce(
        reply([start, proposed, ["token", { text: "Te la" }], ["error", { code: "unavailable" }]]),
      )
      .mockResolvedValueOnce(ok("Aquí la tienes."));
    const chat = setup();
    await chat.send("presupuesto");
    expect(chat.messages.at(-1)).toMatchObject({ failed: true, proposalId: PROPOSAL_ID });
    await chat.retry();
    expect(chat.messages.map((m) => [m.role, m.text, m.proposalId])).toEqual([
      ["user", "presupuesto", undefined],
      ["assistant", "", PROPOSAL_ID],
      ["assistant", "Aquí la tienes.", undefined],
    ]);
    expect((await bodyOf(1)).message).toBe("presupuesto");
  });

  it("CA-PR-85: con el límite de IA agotado la propuesta sigue ahí req('RF-UC-02')", async () => {
    fetchMock.mockResolvedValue(
      reply([start, proposed, ["error", { code: "limit_reached", period_end: PERIOD_END }]]),
    );
    const chat = setup();
    await chat.send("presupuesto");
    expect(chat.blocked).toBe(true);
    expect(chat.proposals[PROPOSAL_ID]!.status).toBe("pending");
    expect(chat.draftToRestore).toBeNull();
  });

  it("tras cerrar sesión no queda ninguna ni entra una respuesta tardía req('RNF-08')", async () => {
    fetchMock.mockResolvedValue(reply([start, proposed, ["done"]]));
    const chat = setup();
    await chat.send("presupuesto");
    chat.reset();
    chat.setProposal(proposal({ status: "executed" }));
    expect(chat.proposals).toEqual({});
  });
});
