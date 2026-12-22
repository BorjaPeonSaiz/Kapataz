import { ref } from "vue";
import { defineStore } from "pinia";
import { api } from "@/api/client";
import { currentSpace } from "@/api/space";
import type { paths } from "@/api/schema";
import { clearChat } from "@/features/chat/storage";

type Me = paths["/api/auth/me"]["get"]["responses"][200]["content"]["application/json"];

export const useSessionStore = defineStore("session", () => {
  const user = ref<Me | null>(null);
  const loaded = ref(false);

  async function fetchMe(): Promise<boolean> {
    try {
      const { data } = await api.GET("/api/auth/me");
      user.value = data ?? null;
      currentSpace.value = data?.space ?? "own";
    } catch {
      user.value = null;
    }
    loaded.value = true;
    return user.value !== null;
  }

  // Cierres de sesión (logout, 401, sesión perdida): otros stores se suscriben aquí para vaciar
  // su estado sin que este store los importe (evita la dependencia circular).
  const clearListeners: Array<() => void> = [];

  function onClear(listener: () => void) {
    clearListeners.push(listener);
  }

  function clear() {
    user.value = null;
    currentSpace.value = "own";
    loaded.value = true;
    // La conversación del chat vive en sessionStorage; se borra aunque el store del chat no
    // se haya creado todavía (p. ej. tras una recarga) y sin esperar a que vuelva el mismo usuario.
    clearChat();
    for (const listener of clearListeners) listener();
  }

  async function logout() {
    try {
      await api.POST("/api/auth/logout");
    } finally {
      clear();
    }
  }

  return { user, loaded, fetchMe, clear, logout, onClear };
});
