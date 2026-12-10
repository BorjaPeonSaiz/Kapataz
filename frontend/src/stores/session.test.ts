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

const USER = { user_id: "u1", email: "a@b.c", tenant_id: "t1" };
const KEY = "kapataz.chat";
const stored = { conversationId: null, messages: [{ id: 1, role: "user" as const, text: "hola" }] };

beforeEach(() => {
  fetchMock.mockReset();
  sessionStorage.clear();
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

  it("logout() borra la conversación aunque falle la petición req('RNF-08')", async () => {
    const session = useSessionStore();
    session.user = USER;
    saveChat("u1", stored);
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await expect(session.logout()).rejects.toThrow();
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
