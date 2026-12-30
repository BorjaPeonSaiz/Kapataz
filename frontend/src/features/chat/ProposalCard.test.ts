import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { QUOTE_ID, source, testRouter, totals } from "@/features/quotes/testing";
import { spaceChanged } from "@/api/space";
import { online } from "@/lib/online";
import { formatTime } from "@/lib/format";
import { useChatStore } from "@/stores/chat";
import { useSessionStore } from "@/stores/session";
import ProposalCard from "./ProposalCard.vue";
import type { Proposal } from "./proposal";
import { PROPOSAL_ID, problem, proposal, proposedLine, proposedQuote } from "./testing";
import { testUser } from "@/test/user";

const NOW = new Date("2026-12-15T10:00:00Z");
let wrapper: VueWrapper | null = null;

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });
const executed = (over: Partial<Proposal> = {}) =>
  proposal({
    status: "executed",
    result: { kind: "quote", id: QUOTE_ID, number: "P-2026-0015", exists: true, invoice_id: null },
    ...over,
  });

/** Monta la tarjeta con la propuesta ya recibida o, con `null`, como tras recargar. */
async function mountCard(known: Proposal | null = proposal()) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser();
  const chat = useChatStore();
  chat.messages = [{ id: 1, role: "assistant", text: "Texto.", proposalId: PROPOSAL_ID }];
  if (known) chat.setProposal(known);
  wrapper = mount(ProposalCard, {
    props: { proposalId: PROPOSAL_ID },
    attachTo: document.body,
    global: { plugins: [pinia, testRouter()] },
  });
  await flushPromises();
  return wrapper;
}

const state = (w: VueWrapper) => w.get("[data-testid='proposal-card']").attributes("data-state");
const button = (w: VueWrapper, text: string) => w.findAll("button").find((b) => b.text() === text);
const announced = (w: VueWrapper) => (w.emitted("announce") ?? []).map(([text]) => text);
async function press(w: VueWrapper, text: string) {
  const target = button(w, text)!;
  target.element.focus();
  await target.trigger("click");
  await flushPromises();
}
const requested = (n = 0) => {
  const r = fetchMock.mock.calls[n]![0] as Request;
  return `${r.method} ${new URL(r.url).pathname}`;
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOW });
  fetchMock.mockReset();
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  spaceChanged.value = false;
  vi.useRealTimers();
});

describe("tarjeta pendiente", () => {
  it("sin conexión no se confirma ni se descarta, y dice por qué req('RF-MO-03') req('RN-06')", async () => {
    const w = await mountCard();
    online.value = false;
    await flushPromises();
    const actions = w.findAll("button[aria-describedby='offline-notice']");
    expect(actions).toHaveLength(2);
    for (const action of actions) await action.trigger("click");
    online.value = true;
    await flushPromises();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("CA-PR-71: contenido, origen, totales, caducidad y botones req('RF-PR-03') req('RN-06')", async () => {
    const w = await mountCard();
    const card = w.get("section");
    expect(card.classes()).toContain("border-dashed");
    expect(card.text()).toContain("Crear presupuesto para Ana Gil");
    expect(card.text()).toContain("Se guarda como borrador: no se envía ni se emite nada.");
    expect(card.text()).toContain("Mediana de 12 facturas");
    expect(card.text()).toContain("IVA pendiente");
    expect(card.text()).toContain("Total sin IVA");
    expect(w.get("[data-testid='proposal-total']").text()).toMatch(/^135,00\s€$/);
    expect(card.text()).toContain(
      `Puedes confirmarla hasta las ${formatTime(proposal().expires_at)}.`,
    );
    expect(button(w, "Confirmar")!.classes()).toContain("min-h-12");
    expect(button(w, "Descartar")!.classes()).toContain("min-h-11");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("CA-PR-72: avisa del cliente nuevo; si ya existe, no req('RF-PR-03')", async () => {
    const customer = { id: null, name: "Ana Gil", is_new: true };
    const w = await mountCard(proposal({ quote: proposedQuote({ customer }) }));
    expect(w.get("[data-testid='new-customer']").text()).toBe(
      "Cliente nuevo: «Ana Gil» no está en tus clientes. Se creará al confirmar, solo con el nombre.",
    );
    wrapper!.unmount();
    expect((await mountCard()).find("[data-testid='new-customer']").exists()).toBe(false);
  });

  it("CA-PR-121: enseña el asunto que se guarda; sin asunto, nada req('RN-04')", async () => {
    const quote = proposedQuote({ subject: "Reforma de la cocina. Tel. 600 000 000" });
    const w = await mountCard(proposal({ quote }));
    expect(w.get("[data-testid='proposal-subject']").text()).toBe(
      "Asunto: Reforma de la cocina. Tel. 600 000 000",
    );
    wrapper!.unmount();
    expect((await mountCard()).find("[data-testid='proposal-subject']").exists()).toBe(false);
  });

  it("CA-PR-121: marca las líneas de material, también las plegadas req('RN-04')", async () => {
    const lines = Array.from({ length: 7 }, (_, i) =>
      proposedLine({
        position: i + 1,
        description: `Línea ${i + 1}`,
        is_material: i === 1 || i === 6,
      }),
    );
    const w = await mountCard(proposal({ quote: proposedQuote({ lines }) }));
    expect(w.findAll("[data-testid='line-material']").map((m) => m.text())).toEqual([
      "Es material",
    ]);
    await press(w, "Ver las 7 líneas");
    expect(w.findAll("[data-testid='line-material']")).toHaveLength(2);
  });

  it("CA-PR-73: una línea sin precio se ve y se puede confirmar igual req('RN-06')", async () => {
    const bare = proposedLine({
      position: 2,
      description: "Enchufe en cocina",
      unit_price: null,
      amount: null,
      price_source: source({ kind: "none", sample_count: 2 }),
    });
    const quote = proposedQuote({
      lines: [proposedLine(), bare],
      totals: totals({ unpriced_lines: 1 }),
    });
    const w = await mountCard(proposal({ quote }));
    expect(w.text()).toContain("—");
    expect(w.findAll("[data-icon='warning']")).toHaveLength(1);
    expect(w.get("[data-testid='unpriced']").text()).toBe(
      "1 línea sin precio: la rellenarás al abrir el presupuesto.",
    );
    expect(button(w, "Confirmar")!.attributes("aria-disabled")).toBeUndefined();
  });

  it("CA-PR-74: con más de 5 líneas se ven 5 y el resto se abre sin mover el foco req('RF-PR-03')", async () => {
    const lines = Array.from({ length: 7 }, (_, i) =>
      proposedLine({ position: i + 1, description: `Trabajo ${i + 1}` }),
    );
    const w = await mountCard(proposal({ quote: proposedQuote({ lines }) }));
    expect(w.text()).toContain("Trabajo 5");
    expect(w.text()).not.toContain("Trabajo 6");
    await press(w, "Ver las 7 líneas");
    expect(w.text()).toContain("Trabajo 7");
    expect(document.activeElement).toBe(button(w, "Ver las 7 líneas")!.element);
  });

  it("CA-PR-75: es un grupo con nombre, sin robar el foco ni leerse entera req('RNF-05')", async () => {
    const w = await mountCard();
    const card = w.get("[role='group']");
    expect(card.attributes("aria-label")).toBe("Propuesta: Crear presupuesto para Ana Gil");
    expect(card.attributes("aria-live")).toBe("off");
    expect(document.activeElement).toBe(document.body);
  });

  it("CA-PR-86: nada de lo que llega se interpreta como HTML req('RN-05')", async () => {
    const evil = '<b>Ana</b><img src="x">';
    const quote = proposedQuote({
      title: `Crear presupuesto para ${evil}`,
      customer: { id: null, name: evil, is_new: true },
      lines: [proposedLine({ description: evil })],
    });
    const w = await mountCard(proposal({ quote }));
    expect(w.find("b").exists()).toBe(false);
    expect(w.find("img").exists()).toBe(false);
    expect(w.get("h3").text()).toContain(evil);
  });

  it("CA-PR-79: al llegar la hora caduca sola, sin botones ni cuenta atrás req('RN-04')", async () => {
    const w = await mountCard();
    vi.advanceTimersByTime(29 * 60_000);
    await flushPromises();
    expect(state(w)).toBe("pending");
    vi.advanceTimersByTime(60_000);
    await flushPromises();
    expect(state(w)).toBe("expired");
    expect(w.text()).toContain("Esta propuesta ha caducado. No se ha guardado nada.");
    expect(button(w, "Confirmar")).toBeUndefined();
    // Sola y sin tocar nada: no mueve el foco.
    expect(document.activeElement).toBe(document.body);
  });

  it("sin carga legible no se puede confirmar req('RN-04')", async () => {
    const w = await mountCard(proposal({ quote: null }));
    expect(state(w)).toBe("gone");
    expect(w.findAll("button")).toHaveLength(0);
  });
});

describe("confirmar y descartar", () => {
  it("CA-PR-76: «Creando…», «Descartar» bloqueado con motivo y un solo envío req('RN-04')", async () => {
    let answer!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
    const w = await mountCard();
    await press(w, "Confirmar");
    const confirming = button(w, "Creando…")!;
    expect(confirming.attributes("aria-busy")).toBe("true");
    const discard = button(w, "Descartar")!;
    expect(discard.attributes("aria-disabled")).toBe("true");
    const reason = document.getElementById(discard.attributes("aria-describedby")!);
    expect(reason?.textContent).toBe("Espera a que termine.");
    await confirming.trigger("click");
    await discard.trigger("click");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(requested()).toBe(`POST /api/pending-actions/${PROPOSAL_ID}/confirm`);
    expect(announced(w)).toEqual(["Creando el presupuesto"]);
    answer(json(executed()));
    await flushPromises();
    expect(state(w)).toBe("created");
  });

  it("CA-PR-77: creado con borde continuo, enlace con el foco y anuncio req('RF-PR-03')", async () => {
    fetchMock.mockResolvedValue(json(executed()));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(w.get("section").classes()).not.toContain("border-dashed");
    expect(w.text()).toContain("Presupuesto P-2026-0015 creado como borrador");
    expect(w.text()).toMatch(/Ana Gil · Total sin IVA: 135,00\s€/);
    const link = w.get("a");
    expect(link.text()).toBe("Abrir el presupuesto");
    expect(link.attributes("href")).toBe(`/presupuestos/${QUOTE_ID}`);
    expect(document.activeElement).toBe(link.element);
    expect(announced(w).at(-1)).toBe("Presupuesto P-2026-0015 creado como borrador.");
    expect(w.findAll("button")).toHaveLength(0);
  });

  it("CA-PR-77: si el foco se fue al campo del chat mientras tanto, no se lo quita req('RNF-05')", async () => {
    let answer!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
    const w = await mountCard();
    await press(w, "Confirmar");
    const field = document.body.appendChild(document.createElement("input"));
    field.focus();
    answer(json(executed()));
    await flushPromises();
    expect(state(w)).toBe("created");
    expect(document.activeElement).toBe(field);
    field.remove();
  });

  it("CA-PR-78: descartada sin hoja ni botones y con el foco en el título req('RN-04')", async () => {
    fetchMock.mockResolvedValue(json(proposal({ status: "discarded" })));
    const w = await mountCard();
    await press(w, "Descartar");
    expect(requested()).toBe(`POST /api/pending-actions/${PROPOSAL_ID}/discard`);
    expect(w.text()).toContain("Propuesta descartada. No se ha guardado nada.");
    expect(button(w, "Confirmar")).toBeUndefined();
    expect(document.activeElement).toBe(w.get("h3").element);
    expect(announced(w).at(-1)).toBe("Propuesta descartada.");
  });

  it("CA-PR-79: caducada según el servidor req('RN-04')", async () => {
    fetchMock.mockResolvedValue(problem(409, "accion-pendiente-caducada"));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(state(w)).toBe("expired");
    expect(button(w, "Confirmar")).toBeUndefined();
  });

  it("CA-PR-80: desactualizada, sin botones y sin el motivo concreto req('RN-04')", async () => {
    fetchMock.mockResolvedValue(problem(409, "propuesta-desactualizada"));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(state(w)).toBe("stale");
    expect(w.text()).toContain("Esta propuesta ya no está al día: algo ha cambiado");
    expect(button(w, "Confirmar")).toBeUndefined();
    expect(button(w, "Descartar")).toBeUndefined();
  });

  it("CA-PR-81: 429 bloquea los botones hasta que pasa Retry-After req('RN-04')", async () => {
    fetchMock.mockResolvedValueOnce(problem(429, "demasiadas-peticiones", { "Retry-After": "12" }));
    const w = await mountCard();
    await press(w, "Confirmar");
    const confirm = button(w, "Confirmar")!;
    expect(confirm.attributes("aria-disabled")).toBe("true");
    const reason = document.getElementById(confirm.attributes("aria-describedby")!);
    expect(reason?.textContent).toContain("Espera 12 segundos y vuelve a intentarlo.");
    await confirm.trigger("click");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(12_000);
    await flushPromises();
    expect(button(w, "Confirmar")!.attributes("aria-disabled")).toBeUndefined();
    expect(w.text()).not.toContain("Espera 12 segundos");
  });

  it("CA-PR-82: tras un fallo se reintenta y queda creado una sola vez req('RN-04') req('RNF-08')", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("red")).mockResolvedValueOnce(json(executed()));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(w.get("[role='alert']").text()).toBe("No hay conexión. No se ha guardado nada.");
    expect(document.activeElement).toBe(button(w, "Volver a intentarlo")!.element);
    await press(w, "Volver a intentarlo");
    expect(requested(1)).toBe(requested(0));
    expect(state(w)).toBe("created");
  });

  it("CA-PR-82: un 5xx dice que no se ha guardado nada; al descartar, otra frase req('RNF-08')", async () => {
    fetchMock.mockImplementation(async () => problem(503, "error-interno"));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(w.get("[role='alert']").text()).toBe(
      "No se ha podido crear el presupuesto. No se ha guardado nada. Inténtalo de nuevo.",
    );
    await press(w, "Descartar");
    expect(w.get("[role='alert']").text()).toBe(
      "No se ha podido descartar la propuesta. Inténtalo de nuevo.",
    );
  });

  it("si ya se resolvió en otra pestaña, manda lo que diga el servidor req('RN-04')", async () => {
    fetchMock
      .mockResolvedValueOnce(problem(409, "cambio-de-estado-de-accion-pendiente-no-permitido"))
      .mockResolvedValueOnce(json(executed()));
    const w = await mountCard();
    await press(w, "Descartar");
    expect(requested(1)).toBe(`GET /api/pending-actions/${PROPOSAL_ID}`);
    expect(state(w)).toBe("created");
  });

  it("un 409 sin explicación deja la propuesta sin botones req('RN-04')", async () => {
    fetchMock
      .mockResolvedValueOnce(problem(409, "accion-pendiente-rechazada"))
      .mockResolvedValueOnce(json(proposal()));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(state(w)).toBe("stale");
  });

  it("sin suscripción activa lo dice y no crea nada req('RN-12')", async () => {
    fetchMock.mockResolvedValue(problem(403, "suscripcion-inactiva"));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(w.get("[role='alert']").text()).toContain("Tu suscripción no está activa");
    expect(state(w)).toBe("pending");
  });

  it("R8-F-05: con el espacio cambiado en otra pestaña lo dice y no la da por desactualizada req('RN-04')", async () => {
    fetchMock.mockResolvedValue(problem(409, "espacio-cambiado"));
    const w = await mountCard();
    await press(w, "Confirmar");
    expect(w.get("[role='alert']").text()).toContain(
      "Has entrado o salido de la demostración en otra pestaña",
    );
    expect(state(w)).toBe("pending");
  });
});

describe("al recargar la página", () => {
  it("CA-PR-83: comprueba y enseña el estado real, sin anuncios ni foco req('RN-04')", async () => {
    for (const [status, expected] of [
      ["pending", "pending"],
      ["executed", "created"],
      ["discarded", "discarded"],
      ["expired", "expired"],
    ] as const) {
      let answer!: (r: Response) => void;
      fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
      const w = await mountCard(null);
      expect(state(w)).toBe("checking");
      expect(w.text()).toContain("Comprobando la propuesta…");
      expect(w.findAll("button")).toHaveLength(0);
      answer(json(status === "executed" ? executed() : proposal({ status })));
      await flushPromises();
      expect(state(w)).toBe(expected);
      expect(announced(w)).toEqual([]);
      expect(document.activeElement).toBe(document.body);
      w.unmount();
      wrapper = null;
    }
  });

  it("CA-PR-84: si no se puede comprobar, se reintenta; si no existe, sin botones req('RNF-08')", async () => {
    fetchMock
      .mockRejectedValueOnce(new TypeError("red"))
      .mockResolvedValueOnce(problem(404, "accion-pendiente-no-encontrada"));
    const w = await mountCard(null);
    expect(w.text()).toContain("No se puede comprobar esta propuesta ahora.");
    await press(w, "Volver a intentarlo");
    expect(w.text()).toContain("Esta propuesta ya no está disponible.");
    expect(w.findAll("button")).toHaveLength(0);
  });
});
