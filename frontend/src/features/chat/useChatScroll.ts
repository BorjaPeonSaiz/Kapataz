import { nextTick, onBeforeUnmount, ref, type Ref } from "vue";

// Seguir el final solo si el usuario estaba abajo (a menos de 80 px); si lee más arriba, no se
// mueve y se ofrece «Ir al final». Sin desplazamiento suave (docs/06-diseno-chat.md §9).
const NEAR_BOTTOM_PX = 80;

export function useChatScroll(scroller: Ref<HTMLElement | null>) {
  const atBottom = ref(true);
  let off: (() => void) | null = null;

  function measure() {
    const el = scroller.value;
    if (!el) return;
    atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX;
  }

  function attach() {
    const el = scroller.value;
    if (!el || off) return;
    el.addEventListener("scroll", measure, { passive: true });
    off = () => el.removeEventListener("scroll", measure);
  }

  async function toEnd() {
    await nextTick();
    const el = scroller.value;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    atBottom.value = true;
  }

  /** Tras un cambio del contenido: baja solo si ya estaba abajo. */
  async function follow() {
    // Se mide antes de que el DOM crezca con lo nuevo.
    const wasAtBottom = atBottom.value;
    await nextTick();
    const el = scroller.value;
    if (!el) return;
    if (wasAtBottom) el.scrollTop = el.scrollHeight;
    else measure();
  }

  onBeforeUnmount(() => off?.());

  return { atBottom, attach, follow, toEnd };
}
