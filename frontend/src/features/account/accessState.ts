// Lo que pasa de una pantalla del acceso a otra. Vive en memoria: el email no va en la URL, que
// acabaría en el historial y en los logs del proxy.
import { ref } from "vue";

/** El email que se está escribiendo, para no pedirlo dos veces. */
export const typedEmail = ref("");

/** Se acaba de poner una contraseña nueva: lo dice la pantalla de acceso. */
export const passwordWasReset = ref(false);

/** Una pantalla ha descubierto que la sesión ya no vale: lo dice la de acceso. */
export const sessionEnded = ref(false);
