import { ref } from "vue";

/**
 * Sube con cada 401 `no-autenticado`: la sesión ha caducado o se ha cerrado desde otro sitio. El
 * cliente de la API no puede importar el store de la sesión, que lo usa a él.
 */
export const sessionRejections = ref(0);
