import createClient, { type Middleware } from "openapi-fetch";
import { online } from "@/lib/online";
import { aiNoticeStale } from "./aiNotice";
import type { paths } from "./schema";
import { PROBLEM, problemType } from "./problem";
import { sessionRejections } from "./session";
import { currentSpace, SPACE_HEADER, spaceChanged } from "./space";

// Con HTTPS la cookie lleva el prefijo __Host- (F-07); en local por http, con
// COOKIE_SECURE=false, va sin él. Manda la del prefijo si están las dos.
const CSRF_COOKIES = ["__Host-kapataz_csrf", "kapataz_csrf"] as const;
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

export function readCookie(name: string, source: string = document.cookie): string | undefined {
  for (const part of source.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

export function readCsrfCookie(source: string = document.cookie): string | undefined {
  for (const name of CSRF_COOKIES) {
    const value = readCookie(name, source);
    if (value) return value;
  }
  return undefined;
}

export async function fetchCsrf(): Promise<string | undefined> {
  await fetch("/api/auth/csrf", { credentials: "same-origin" });
  return readCsrfCookie();
}

// El token CSRF va firmado por el servidor y ligado a la sesión: la SPA solo copia la
// cookie en la cabecera. Si la cookie aún no existe, se pide antes con GET /api/auth/csrf;
// el inicio y el cierre de sesión ya la renuevan en su respuesta.
const originals = new WeakMap<Request, Request>();
const retried = new WeakSet<Request>();

const csrf: Middleware = {
  async onRequest({ request }) {
    if (SAFE_METHODS.has(request.method)) return undefined;
    const token = readCsrfCookie() ?? (await fetchCsrf());
    if (token) request.headers.set("X-CSRF-Token", token);
    originals.set(request, request.clone());
    return request;
  },
  // Si el servidor rechaza el token (csrf-no-valido), se renueva y se reintenta una sola vez.
  async onResponse({ request, response }) {
    const original = originals.get(request);
    originals.delete(request);
    if (!original || retried.has(request) || response.status !== 403) return undefined;
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => null);
    if (problemType(body) !== PROBLEM.csrfInvalid) return undefined;
    const token = await fetchCsrf();
    if (!token) return undefined;
    const retry = new Request(original);
    retried.add(retry);
    retry.headers.set("X-CSRF-Token", token);
    return fetch(retry);
  },
};

// Sin conexión ninguna escritura sale ni se encola (RF-MO-03, ADR-027). Apagar los botones no basta:
// también escriben el guardado automático y lo que ya estaba en marcha. Falla como un corte de red.
export const connection: Middleware = {
  onRequest({ request }) {
    if (!SAFE_METHODS.has(request.method) && !online.value) throw new TypeError("offline");
    return undefined;
  },
};

// Cada escritura dice en qué espacio cree estar la pestaña. Si la sesión está en otro, el servidor
// no escribe nada (409 `espacio-cambiado`) y la pestaña lo enseña para que se recargue.
const space: Middleware = {
  onRequest({ request }) {
    if (SAFE_METHODS.has(request.method)) return undefined;
    request.headers.set(SPACE_HEADER, currentSpace.value);
    return request;
  },
  async onResponse({ response }) {
    if (response.status !== 409) return undefined;
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => null);
    if (problemType(body) === PROBLEM.spaceChanged) spaceChanged.value = true;
    return undefined;
  },
};

// La pestaña cree que el aviso de IA está aceptado, o quiere aceptar un texto que ya no es el
// vigente: se dice en un solo sitio, para cualquier ruta que use la IA.
const aiNotice: Middleware = {
  async onResponse({ response }) {
    if (response.status !== 403 && response.status !== 409) return undefined;
    const type = problemType(
      await response
        .clone()
        .json()
        .catch(() => null),
    );
    if (type === PROBLEM.aiNoticePending || type === PROBLEM.aiNoticeChanged) {
      aiNoticeStale.value = true;
    }
    return undefined;
  },
};

// La sesión ya no vale: se dice en un solo sitio, para cualquier pantalla (S7-06).
const session: Middleware = {
  async onResponse({ response }) {
    if (response.status !== 401) return undefined;
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => null);
    if (problemType(body) === PROBLEM.notAuthenticated) sessionRejections.value++;
    return undefined;
  },
};

export const api = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "",
  credentials: "same-origin",
});
api.use(connection, session, space, aiNotice, csrf);
