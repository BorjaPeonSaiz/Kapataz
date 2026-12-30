import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, type Router } from "vue-router";

const api = vi.hoisted(() => ({
  listConversations: vi.fn(),
  getConversation: vi.fn(),
  deleteConversation: vi.fn(),
}));
vi.mock("./api", () => api);

import { useChatStore } from "@/stores/chat";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import ConversationListView from "./ConversationListView.vue";

const row = (id: string, title: string) => ({
  id,
  title,
  last_message_at: "2026-12-29T10:42:00Z",
});
const ROWS = [row("c1", "¿Cuánto me deben?"), row("c2", "Presupuesto para Ana")];
const page = (items = ROWS, next: string | null = null) => ({
  ok: true,
  data: { items, next_cursor: next, counts: null },
});

let w: VueWrapper;
let router: Router;

async function open() {
  setActivePinia(createPinia());
  useSessionStore().user = testUser();
  const stub = { template: "<div />" };
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: stub },
      { path: "/conversaciones", name: "conversations", component: ConversationListView },
    ],
  });
  await router.push("/conversaciones");
  w = mount(ConversationListView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
}
const rows = () => w.findAll("[data-testid=conversation]");
const button = (text: string) => w.findAll("button").find((b) => b.text() === text)!;
async function openRow(n: number) {
  await rows()[n]!.get("button").trigger("click");
  await flushPromises();
}
async function deleteRow(n: number) {
  await rows()[n]!.findAll("button")[1]!.trigger("click");
  await w.get("[data-testid=sheet-confirm]").trigger("click");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  vi.resetAllMocks();
  api.listConversations.mockResolvedValue(page());
  api.deleteConversation.mockResolvedValue({ ok: true, data: null });
});
afterEach(() => {
  w.unmount();
  document.body.innerHTML = "";
});

describe("Conversaciones (docs/11 §13.1)", () => {
  it("las lista con su primera frase y su fecha, y pide más req('RF-CO-01')", async () => {
    api.listConversations.mockResolvedValueOnce(page([ROWS[0]!], "sigue"));
    await open();
    expect(rows()[0]!.text()).toContain("¿Cuánto me deben?");
    expect(rows()[0]!.text()).toContain("29 dic 2026");
    api.listConversations.mockResolvedValueOnce(page([ROWS[1]!]));
    await button("Ver más").trigger("click");
    await flushPromises();
    expect(api.listConversations).toHaveBeenLastCalledWith("sigue");
    expect(rows()).toHaveLength(2);
    // «Ver más» ya no está: el foco pasa a la primera nueva.
    expect(document.activeElement).toBe(rows()[1]!.get("button").element);
  });

  it("cargando, sin conexión, con fallo y vacía req('RNF-08') req('RNF-10')", async () => {
    let answer!: (value: unknown) => void;
    api.listConversations.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await open();
    expect(w.find("[data-testid=skeleton]").exists()).toBe(true);
    answer({ ok: false, status: 0, offline: true });
    await flushPromises();
    expect(w.text()).toContain("Sin conexión. Las conversaciones se cargarán cuando vuelva.");
    api.listConversations.mockResolvedValueOnce({ ok: false, status: 500 });
    await button("Volver a intentarlo").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("No se han podido cargar las conversaciones");
    api.listConversations.mockResolvedValueOnce(page([]));
    await button("Volver a intentarlo").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Todavía no has hablado con el asistente");
    expect(w.findAll("a").some((a) => a.text() === "Ir al chat")).toBe(true);
  });

  it("al pulsar una, la abre en el chat req('RF-CO-01')", async () => {
    api.getConversation.mockResolvedValue({
      ok: true,
      data: {
        id: "c2",
        truncated: false,
        messages: [{ role: "user", text: "Presupuesto", proposal_id: null, had_detail: false }],
      },
    });
    await open();
    await openRow(1);
    expect(router.currentRoute.value.name).toBe("chat");
    expect(useChatStore().conversationId).toBe("c2");
  });

  it("si ya no está, lo dice y pone la lista al día req('RNF-08')", async () => {
    api.getConversation.mockResolvedValue({ ok: false, status: 404 });
    await open();
    api.listConversations.mockResolvedValueOnce(page([ROWS[1]!]));
    await openRow(0);
    expect(w.text()).toContain("Esa conversación ya no está disponible.");
    expect(rows()).toHaveLength(1);
    expect(router.currentRoute.value.name).toBe("conversations");
  });

  it("borrar pide confirmación, dice qué se queda y olvida la del chat req('RNF-12')", async () => {
    await open();
    const forget = vi.spyOn(useChatStore(), "forget");
    await rows()[0]!.findAll("button")[1]!.trigger("click");
    expect(w.get("[role=dialog]").text()).toContain("Lo que ya hayas creado desde ella");
    expect(api.deleteConversation).not.toHaveBeenCalled();
    api.listConversations.mockResolvedValueOnce(page([ROWS[1]!]));
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await flushPromises();
    expect(api.deleteConversation).toHaveBeenCalledWith("c1");
    expect(forget).toHaveBeenCalledWith("c1");
    expect(rows()).toHaveLength(1);
    expect(w.text()).toContain("Conversación borrada.");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("la que ya se había borrado no es un error; sin red, sí req('RNF-08')", async () => {
    await open();
    api.deleteConversation.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    await deleteRow(0);
    expect(w.get("[role=alert]").text()).toContain("No hay conexión.");
    expect(rows()).toHaveLength(2);
    api.deleteConversation.mockResolvedValueOnce({ ok: false, status: 404 });
    await deleteRow(0);
    expect(w.find("[role=alert]").exists()).toBe(false);
    expect(w.text()).toContain("Conversación borrada.");
  });

  it("si se va antes de que se abra, no le lleva al chat req('RNF-08')", async () => {
    let answer!: (value: unknown) => void;
    api.getConversation.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await open();
    const push = vi.spyOn(router, "push");
    await openRow(0);
    w.unmount();
    answer({ ok: true, data: { id: "c1", truncated: false, messages: [] } });
    await flushPromises();
    expect(push).not.toHaveBeenCalled();
    expect(useChatStore().conversationId).toBeNull();
  });

  it("mientras el asistente responde no se abre ni se borra ninguna req('RNF-08')", async () => {
    await open();
    useChatStore().pending = "";
    await rows()[0]!.findAll("button")[1]!.trigger("click");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.text()).toContain("El asistente está respondiendo.");
    await openRow(0);
    expect(api.getConversation).not.toHaveBeenCalled();
  });
});
