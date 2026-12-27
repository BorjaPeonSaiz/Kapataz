// El servidor no deja usar la IA porque el aviso vigente es otro que el de esta pestaña: hay un
// texto nuevo desde que se cargó (403 `aviso-de-ia-pendiente`, 409 `aviso-de-ia-cambiado`).
import { ref } from "vue";

export const aiNoticeStale = ref(false);
