import { useRouter } from "vue-router";
import { useSessionStore } from "@/stores/session";
import { sessionEnded } from "./accessState";

/** La sesión se cerró desde otro dispositivo, o ha caducado: al acceso, que lo dice. */
export function useSessionLost() {
  const router = useRouter();
  const session = useSessionStore();
  return () => {
    session.clear();
    sessionEnded.value = true;
    void router.replace({ name: "login" });
  };
}
