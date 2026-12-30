// Si el dispositivo tiene red (RF-MO-03, ADR-027). «Con red» no asegura que el servidor conteste:
// de eso avisa cada pantalla cuando falla su petición.
import { ref } from "vue";

export const online = ref(navigator.onLine !== false);

window.addEventListener("online", () => (online.value = true));
window.addEventListener("offline", () => (online.value = false));
