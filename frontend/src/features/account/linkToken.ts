import type { RouteLocationNormalizedLoaded } from "vue-router";

/** El token del enlace que llegó por correo; vacío si la dirección no lo trae. */
export function linkToken(route: RouteLocationNormalizedLoaded): string {
  const raw = route.query.token;
  return (Array.isArray(raw) ? raw[0] : raw) ?? "";
}
