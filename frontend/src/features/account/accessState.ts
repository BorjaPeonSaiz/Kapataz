// Lo que pasa de una pantalla del acceso a otra. Vive en memoria: el email no va en la URL, que
// acabaría en el historial y en los logs del proxy.
import { ref } from "vue";

/** El email que se está escribiendo, para no pedirlo dos veces. */
export const typedEmail = ref("");

/** Se acaba de poner una contraseña nueva: lo dice la pantalla de acceso. */
export const passwordWasReset = ref(false);

/** La sesión se ha perdido con una pantalla abierta: lo dice la de acceso. */
export const sessionEnded = ref(false);

let left: { userId: string; path: string } | null = null;

/** Dónde estaba quien ha perdido la sesión. */
export function rememberPlace(userId: string, path: string) {
  left = { userId, path };
}

/** La página a la que vuelve, una sola vez y solo si entra la misma persona. */
export function takePlace(userId: string | undefined): string | null {
  const place = left?.userId === userId ? (left?.path ?? null) : null;
  left = null;
  return place;
}
