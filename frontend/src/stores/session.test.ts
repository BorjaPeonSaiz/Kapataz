import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { saveChat } from "@/features/chat/storage";
import { useChatStore } from "./chat";
import { useSessionStore } from "./session";
import { testUser } from "@/test/user";

const USER = testUser();
const KEY = "kapataz.chat";
const stored = { conversationId: null, messages: [{ id: 1, role: "user" as const, text: "hola" }] };

beforeEach(() => {
  fetchMock.mockReset();
  sessionStorage.clear();
  localStorage.clear();
  document.cookie = "kapataz_csrf=token";
  setActivePinia(createPinia());
});

describe("cierre de sesión y conversación del chat (S6-11)", () => {
  it("clear() borra la conversación de sessionStorage aunque el store del chat no exista req('RNF-08')", () => {
    const session = useSessionStore();
    session.user = USER;
    saveChat("u1", stored);
    expect(sessionStorage.getItem(KEY)).not.toBeNull();
    session.clear();
    expect(sessionStorage.getItem(KEY)).toBeNull();
    expect(session.user).toBeNull();
  });

  it("clear() vacía también los mensajes del store del chat req('RNF-08')", () => {
    const session = useSessionStore();
    session.user = USER;
    const chat = useChatStore();
    chat.restore();
    chat.messages.push({ id: 1, role: "user", text: "hola" });
    session.clear();
    expect(chat.messages).toEqual([]);
    expect(chat.conversationId).toBeNull();
  });

  it("S10-22: logout() borra la conversación aunque falle la petición, y lo dice req('RNF-08') req('RF-AC-02')", async () => {
    const session = useSessionStore();
    session.user = USER;
    saveChat("u1", stored);
    fetchMock.mockRejectedValue(new TypeError("offline"));
    expect(await session.logout()).toBe(false);
    expect(session.logoutPending).toBe(true);
    expect(sessionStorage.getItem(KEY)).toBeNull();
    expect(session.user).toBeNull();
  });

  it("un usuario distinto que entra después no ve la conversación anterior req('RNF-08')", () => {
    const session = useSessionStore();
    session.user = USER;
    saveChat("u1", stored);
    session.clear();
    session.user = { ...USER, user_id: "u1" };
    const chat = useChatStore();
    chat.restore();
    expect(chat.messages).toEqual([]);
  });
});

describe("lo que queda en el dispositivo", () => {
  it("S10-49: con la sesión caducada se borra la conversación; sin poder preguntar, no req('RNF-08') req('RF-AC-02')", async () => {
    const session = useSessionStore();
    saveChat("u1", stored);
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await session.fetchMe();
    expect(sessionStorage.getItem(KEY)).not.toBeNull();
    fetchMock.mockResolvedValueOnce(new Response("{}", { status: 401 }));
    await session.fetchMe();
    expect(sessionStorage.getItem(KEY)).toBeNull();
  });

  it("S10-48: cerrar sesión avisa a las demás ventanas y no deja rastro req('RF-AC-02')", async () => {
    const session = useSessionStore();
    session.user = USER;
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const set = vi.spyOn(Storage.prototype, "setItem");
    await session.logout();
    expect(set).toHaveBeenCalledWith("kapataz.loggedOut", expect.anything());
    set.mockRestore();
    expect(localStorage.length).toBe(0);
  });
});

describe("cierre que el servidor no confirma (S10-22)", () => {
  const paths = () => fetchMock.mock.calls.map((c) => new URL((c[0] as Request).url).pathname);
  const reopen = () => {
    setActivePinia(createPinia());
    fetchMock.mockReset();
    return useSessionStore();
  };

  it.each([
    ["sin red", () => Promise.reject(new TypeError("offline"))],
    ["con un 500", () => Promise.resolve(new Response(null, { status: 500 }))],
  ])("%s, al recargar no se abre la sesión hasta cerrarla req('RF-AC-02')", async (_, fail) => {
    const session = useSessionStore();
    session.user = USER;
    fetchMock.mockImplementation(fail);
    expect(await session.logout()).toBe(false);
    expect(session.user).toBeNull();

    // Se recarga y sigue sin poderse cerrar: la cookie vale, pero no se pregunta de quién es.
    let next = reopen();
    fetchMock.mockImplementation(fail);
    expect(await next.fetchMe()).toBe(false);
    expect(paths()).toEqual(["/api/auth/logout"]);
    expect(next.logoutPending).toBe(true);

    // Vuelve la conexión: primero se cierra y después se mira si hay sesión.
    next = reopen();
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response("{}", { status: 401 }));
    expect(await next.fetchMe()).toBe(false);
    expect(paths()).toEqual(["/api/auth/logout", "/api/auth/me"]);
    expect(next.logoutPending).toBe(false);
  });

  it("confirmado, no deja nada apuntado req('RF-AC-02')", async () => {
    const session = useSessionStore();
    session.user = USER;
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    expect(await session.logout()).toBe(true);
    expect(localStorage.length).toBe(0);
  });
});
