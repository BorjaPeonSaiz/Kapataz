import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { navigation } from "@/api/space";
import { useQuotesStore } from "@/stores/quotes";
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
    expect(space.problem.value).toBe("errors.problem.demoUnavailable");
    // Se vació desde otra pestaña: la hoja pasa a ofrecer la carga.
    expect(space.demoAvailable.value).toBe(false);
    expect(sessionStorage.getItem("kapataz:otra-cosa")).toBe("x");
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("cargar y vaciar los datos de ejemplo", () => {
  const sent = () =>
    fetchMock.mock.calls.map(
      ([r]) => `${(r as Request).method} ${new URL((r as Request).url).pathname}`,
    );

  it("carga el oficio elegido y entra req('RF-CF-04')", async () => {
    useSessionStore().user = testUser();
    fetchMock
      .mockResolvedValueOnce(json(200, { space: "own", demo_available: true }))
      .mockResolvedValueOnce(json(200, { space: "demo" }));
    const space = useSpace();
    expect(await space.load("albanil")).toBe(true);
    expect(sent()).toEqual(["POST /api/auth/space", "PUT /api/auth/space"]);
    const load = fetchMock.mock.calls[0]![0] as Request;
    expect(await load.clone().json()).toEqual({ trade: "albanil" });
    expect(reload).toHaveBeenCalledWith("/");
  });

  it("si ya los había, solo entra req('RF-CF-04')", async () => {
    useSessionStore().user = testUser();
    fetchMock
      .mockResolvedValueOnce(json(409, { type: "/problemas/espacio-de-demostracion-ya-existe" }))
      .mockResolvedValueOnce(json(200, { space: "demo" }));
    expect(await useSpace().load("electricista")).toBe(true);
    expect(sent()).toEqual(["POST /api/auth/space", "PUT /api/auth/space"]);
  });

  it("si la carga falla no entra, lo dice y se puede repetir req('RF-CF-04')", async () => {
    useSessionStore().user = testUser();
    const space = useSpace();
    fetchMock.mockResolvedValueOnce(json(503, { type: "/problemas/demostracion-no-cargada" }));
    expect(await space.load("electricista")).toBe(false);
    expect(space.problem.value).toBe("errors.problem.demoLoadFailed");
    fetchMock.mockRejectedValueOnce(new TypeError("sin red"));
    expect(await space.load("electricista")).toBe(false);
    expect(space.problem.value).toBe("demo.load.failed");
    expect(space.switching.value).toBe(false);
    expect(space.demoAvailable.value).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("si carga pero no consigue entrar, lo siguiente es entrar, no cargar otra vez req('RF-CF-04')", async () => {
    useSessionStore().user = testUser();
    fetchMock
      .mockResolvedValueOnce(json(200, { space: "own", demo_available: true }))
      .mockRejectedValueOnce(new TypeError("sin red"));
    const space = useSpace();
    expect(await space.load("electricista")).toBe(false);
    expect(space.problem.value).toBe("demo.failed");
    expect(space.demoAvailable.value).toBe(true);
  });

  it.each([
    ["los borra", 200, {}],
    ["ya los había vaciado otra pestaña", 404, { type: "/problemas/demostracion-no-disponible" }],
  ])(
    "vaciar (%s) vuelve a la cuenta sin dejar nada req('RF-CF-04') req('RN-10')",
    async (_case, status, body) => {
      useSessionStore().user = testUser({ space: "demo", demo_available: true });
      sessionStorage.setItem("kapataz:otra-cosa", "x");
      fetchMock.mockResolvedValueOnce(json(status, body));
      expect(await useSpace().empty()).toBe(true);
      expect(sent()).toEqual(["DELETE /api/auth/space"]);
      expect(sessionStorage.length).toBe(0);
      expect(reload).toHaveBeenCalledWith("/");
    },
  );

  it("si no se pueden vaciar, sigue en la demostración y lo dice req('RF-CF-04')", async () => {
    useSessionStore().user = testUser({ space: "demo", demo_available: true });
    fetchMock.mockResolvedValueOnce(json(409, { type: "/problemas/demostracion-en-uso" }));
    const space = useSpace();
    expect(await space.empty()).toBe(false);
    expect(space.problem.value).toBe("errors.problem.demoInUse");
    expect(space.inDemo.value).toBe(true);
    expect(reload).not.toHaveBeenCalled();
  });

  it("R8-F-10: el fallo y la espera se comparten entre «Más», la banda y la hoja req('RF-CF-04')", async () => {
    useSessionStore().user = testUser({ space: "demo", demo_available: true });
    const menu = useSpace();
    const band = useSpace();
    fetchMock.mockRejectedValueOnce(new TypeError("sin red"));
    const leaving = menu.leave();
    expect(band.switching.value).toBe(true);
    expect(await band.empty()).toBe(false);
    await leaving;
    expect(sent()).toEqual(["PUT /api/auth/space"]);
    expect(band.problem.value).toBe("demo.failed");
    // Al cerrar la sesión no queda nada para quien entre después.
    useSessionStore().clear();
    expect(band.problem.value).toBeNull();
  });

  it("sin suscripción lo dice y los estados vacíos dejan de ofrecerlo req('RN-12')", async () => {
    useSessionStore().user = testUser();
    fetchMock.mockResolvedValueOnce(json(403, { type: "/problemas/suscripcion-inactiva" }));
    const space = useSpace();
    expect(await space.load("electricista")).toBe(false);
    expect(space.problem.value).toBe("errors.problem.subscriptionInactive");
    expect(useQuotesStore().readOnly).toBe(true);
  });
});
