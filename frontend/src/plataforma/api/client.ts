// Cliente de la zona (/api/platform, ADR-031): su contrato, su cookie y su CSRF, distintos de los
// de los clientes (K8).
import createClient, { type Middleware } from "openapi-fetch";
import { connection, fetchCsrf, readCookie } from "@/api/client";
import { PROBLEM, problemType } from "@/api/problem";
import { sessionLost, sessionUsed } from "../session";
import type { paths } from "./schema";

const SESSION = "/api/platform/session";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

const zoneCsrf = () =>
  readCookie("__Host-kapataz_platform_csrf") || readCookie("kapataz_platform_csrf");

const isEntry = (request: Request) =>
  request.method === "POST" && new URL(request.url).pathname === SESSION;

const csrf: Middleware = {
  async onRequest({ request }) {
    if (SAFE_METHODS.has(request.method)) return undefined;
    // Al entrar aún no hay sesión de la zona: lleva el de la app.
    const token = isEntry(request) ? await fetchCsrf() : zoneCsrf();
    if (token) request.headers.set("X-CSRF-Token", token);
    return request;
  },
};

// Sin sesión, toda la zona responde el 404 de una ruta que no existe, o el 403 del CSRF si con ella
// se ha ido la cookie. Lo que falta de verdad dentro de la zona lleva otro tipo.
const session: Middleware = {
  async onResponse({ request, response }) {
    if (response.ok) sessionUsed();
    if (isEntry(request) || (response.status !== 404 && response.status !== 403)) return undefined;
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => null);
    const type = problemType(body);
    if (type === PROBLEM.notFound || type === PROBLEM.csrfInvalid) sessionLost();
    return undefined;
  },
};

export const zone = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "",
  credentials: "same-origin",
});
zone.use(connection, session, csrf);
