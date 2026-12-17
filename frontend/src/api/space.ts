// El espacio en el que esta pestaña cree estar (docs/08 §6.2): la cuenta propia o la
// demostración. Cada escritura lo manda en `X-Kapataz-Space`; el servidor solo lo compara. Si otra
// pestaña ha cambiado de espacio, responde 409 `espacio-cambiado` y esta tiene que recargarse.
import { ref } from "vue";

export type Space = "own" | "demo";

export const SPACE_HEADER = "X-Kapataz-Space";

/** El espacio de la sesión cuando se cargó esta pestaña. */
export const currentSpace = ref<Space>("own");

/** Otra pestaña ha cambiado de espacio: esta no debe seguir escribiendo. */
export const spaceChanged = ref(false);

/**
 * Lleva la pestaña a `path` recargando la página: no queda en memoria nada del otro espacio
 * (CA-FA-07). Se puede sustituir en las pruebas, porque jsdom no navega.
 */
export const navigation = {
  reload(path: string) {
    window.location.assign(path);
  },
};
