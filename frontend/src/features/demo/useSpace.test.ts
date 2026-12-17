import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { navigation } from "@/api/space";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import { useSpace } from "./useSpace";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": status < 400 ? "application/json" : "application/problem+json" },
  });

let reload: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  setActivePinia(createPinia());
  fetchMock.mockReset();
  reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
  useSessionStore().user = testUser({ demo_available: true });
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

describe("cambiar de espacio", () => {
  it("CA-FA-07: al entrar no queda nada del otro espacio en sessionStorage y la pestaña se recarga en el chat req('RF-CF-04') req('RN-10')", async () => {
    sessionStorage.setItem("kapataz:chat", JSON.stringify({ messages: ["algo"] }));
    sessionStorage.setItem("kapataz:otra-cosa", "x");
    fetchMock.mockResolvedValue(json(200, { space: "demo" }));

    const space = useSpace();
    expect(await space.enter()).toBe(true);

    const request = fetchMock.mock.calls[0]![0] as Request;
    expect(request.method).toBe("PUT");
    expect(await request.clone().json()).toEqual({ space: "demo" });
    expect(sessionStorage.length).toBe(0);
    expect(reload).toHaveBeenCalledWith("/");
  });

  it("CA-FA-06: «Salir» vuelve a la cuenta normal req('RF-CF-04')", async () => {
    useSessionStore().user = testUser({ space: "demo", demo_available: true });
    fetchMock.mockResolvedValue(json(200, { space: "own" }));
    const space = useSpace();
    expect(space.inDemo.value).toBe(true);
    await space.leave();
    expect(await (fetchMock.mock.calls[0]![0] as Request).clone().json()).toEqual({
      space: "own",
    });
    expect(reload).toHaveBeenCalledWith("/");
  });

  it("si no hay datos de demostración no se cambia nada y se dice req('RF-CF-04')", async () => {
    sessionStorage.setItem("kapataz:otra-cosa", "x");
    fetchMock.mockResolvedValue(json(404, { type: "/problemas/demostracion-no-disponible" }));
    const space = useSpace();
    expect(await space.enter()).toBe(false);
    expect(space.problem.value).toBe("unavailable");
    expect(sessionStorage.getItem("kapataz:otra-cosa")).toBe("x");
    expect(reload).not.toHaveBeenCalled();
  });
});
