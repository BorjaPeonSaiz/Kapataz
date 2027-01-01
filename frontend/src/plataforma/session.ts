// Quién ha entrado en la zona. La sesión dura 8 horas como mucho y 30 minutos sin uso (K8). Cuándo
// ha acabado lo dice el servidor al pedirle algo; sin pedirle nada, los dos plazos se cuentan aquí,
// para que los correos de los clientes no se queden en una pantalla que nadie mira.
import { ref } from "vue";

export type Admin = { email: string; expires_at: string };

export const admin = ref<Admin | null>(null);
/** La sesión se acabó con la página abierta: lo dice el acceso. */
export const ended = ref(false);

export function sessionLost() {
  if (!admin.value) return;
  ended.value = true;
  admin.value = null;
}

const IDLE_MS = 30 * 60_000;
const CHECK_MS = 30_000;
let lastUse = Date.now();

// Las pestañas comparten la sesión: el uso de una vale para todas, y «Salir», también.
type Message = "used" | "left";
const tabs = new BroadcastChannel("kapataz-administracion");
const tell = (message: Message) => tabs.postMessage(message);

/** El servidor ha atendido una petición de la sesión: los 30 minutos empiezan otra vez. */
export function sessionUsed() {
  lastUse = Date.now();
  tell("used");
}

export function sessionClosed() {
  ended.value = false;
  admin.value = null;
  tell("left");
}

function check() {
  if (!admin.value) return;
  const now = Date.now();
  if (now - lastUse >= IDLE_MS || now >= Date.parse(admin.value.expires_at)) sessionLost();
}

/** Mira cada poco, y al volver a la página: con el equipo suspendido, los temporizadores paran. */
export function watchSession(): () => void {
  const timer = setInterval(check, CHECK_MS);
  const onMessage = ({ data }: MessageEvent<Message>) => {
    if (data === "used") lastUse = Date.now();
    else sessionLost();
  };
  tabs.addEventListener("message", onMessage);
  document.addEventListener("visibilitychange", check);
  window.addEventListener("pageshow", check);
  return () => {
    clearInterval(timer);
    tabs.removeEventListener("message", onMessage);
    document.removeEventListener("visibilitychange", check);
    window.removeEventListener("pageshow", check);
  };
}
