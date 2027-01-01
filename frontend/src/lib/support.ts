// La dirección de soporte (docs/11 §12, RF-SA-08), para los «escríbenos» de la app (SupportText).
// Hasta que se sabe (api/support.ts), o si no hay ninguna, los textos se quedan igual.
import { ref } from "vue";

export const supportEmail = ref<string | null>(null);

/** El enlace de correo. Codificada: una dirección no puede añadir asunto ni destinatarios. */
export const mailto = (address: string) =>
  `mailto:${encodeURIComponent(address).replace("%40", "@")}`;
