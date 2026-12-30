import { afterEach, describe, expect, it, vi } from "vitest";
import { online } from "@/lib/online";
import { api, readCsrfCookie } from "./client";
import { sessionRejections } from "./session";
import { currentSpace, SPACE_HEADER, spaceChanged } from "./space";

const problem = (type: string, status: number) =>
  new Response(JSON.stringify({ type }), {
    status,
    headers: { "content-type": "application/problem+json" },
  });

describe("cliente de API: CSRF", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.cookie = "kapataz_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  it("copia la cookie en X-CSRF-Token y reintenta una sola vez si es csrf-no-valido req('RF-AC-01') owasp('A01')", async () => {
    document.cookie = "kapataz_csrf=viejo";
    const seen: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/api/auth/csrf")) {
        document.cookie = "kapataz_csrf=nuevo";
        return new Response(null, { status: 204 });
      }
      seen.push((input as Request).headers.get("X-CSRF-Token") ?? "");
      return seen.length === 1
        ? problem("/problemas/csrf-no-valido", 403)
        : new Response(null, { status: 204 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { response } = await api.POST("/api/auth/logout", {
      fetch: (r: Request) => fetchMock(r),
    });
    expect(seen).toEqual(["viejo", "nuevo"]);
    expect(response.status).toBe(204);
  });

  it("lee la cookie CSRF con el prefijo __Host- y, en local por http, sin él req('RF-AC-01') owasp('A01')", () => {
    expect(readCsrfCookie("__Host-kapataz_csrf=seguro")).toBe("seguro");
    expect(readCsrfCookie("kapataz_csrf=local")).toBe("local");
    // Si conviven, manda la del prefijo: es la única que el servidor lee con HTTPS.
    expect(readCsrfCookie("kapataz_csrf=colada; __Host-kapataz_csrf=seguro")).toBe("seguro");
    expect(readCsrfCookie("otra=1")).toBeUndefined();
  });
});

describe("cliente de API: espacio de la pestaña", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    currentSpace.value = "own";
    spaceChanged.value = false;
  });

  it("CA-FA-08: cada escritura manda X-Kapataz-Space y una lectura no req('RF-CF-04') req('RN-10')", async () => {
    currentSpace.value = "demo";
    const seen: Array<[string, string | null]> = [];
    const fetchMock = vi.fn(async (r: Request) => {
      seen.push([r.method, r.headers.get(SPACE_HEADER)]);
      return new Response(null, { status: 204 });
    });
    await api.POST("/api/auth/logout", { fetch: fetchMock });
    await api.GET("/api/auth/me", { fetch: fetchMock });
    expect(seen).toEqual([
      ["POST", "demo"],
      ["GET", null],
    ]);
  });

  it("CA-FA-08: un 409 espacio-cambiado avisa a la pestaña y otro 409 no req('RF-CF-04') req('RN-10')", async () => {
    await api.POST("/api/auth/logout", {
      fetch: async () => problem("/problemas/datos-modificados", 409),
    });
    expect(spaceChanged.value).toBe(false);
    await api.POST("/api/auth/logout", {
      fetch: async () => problem("/problemas/espacio-cambiado", 409),
    });
    expect(spaceChanged.value).toBe(true);
  });
});

describe("cliente de API: sin conexión", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    online.value = true;
  });

  it("ninguna escritura sale ni se guarda para después; una lectura sí se intenta req('RF-MO-03')", async () => {
    document.cookie = "kapataz_csrf=token";
    const sent: string[] = [];
    const fetchMock = async (r: Request) => {
      sent.push(r.method);
      return new Response(null, { status: 204 });
    };
    online.value = false;
    const logout = () => api.POST("/api/auth/logout", { fetch: fetchMock });
    await expect(logout()).rejects.toThrow(TypeError);
    await api.GET("/api/auth/me", { fetch: fetchMock });
    expect(sent).toEqual(["GET"]);

    online.value = true;
    await new Promise((resolve) => setTimeout(resolve));
    expect(sent).toEqual(["GET"]);
    await logout();
    expect(sent).toEqual(["GET", "POST"]);
  });
});

describe("cliente de API: sesión perdida (S7-06)", () => {
  it("solo cuenta el 401 de una sesión que ya no vale req('RNF-08')", async () => {
    const get = (type: string) =>
      api.GET("/api/auth/me", { fetch: () => Promise.resolve(problem(type, 401)) });
    const before = sessionRejections.value;
    await get("/problemas/credenciales-no-validas");
    expect(sessionRejections.value).toBe(before);
    const { error } = await get("/problemas/no-autenticado");
    expect(sessionRejections.value).toBe(before + 1);
    // El cuerpo sigue disponible para quien ha preguntado.
    expect(error).toMatchObject({ type: "/problemas/no-autenticado" });
  });
});
