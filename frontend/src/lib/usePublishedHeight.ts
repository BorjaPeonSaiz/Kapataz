import { onBeforeUnmount, onMounted, type Ref } from "vue";

/** Publica el alto de una franja en una variable CSS, para lo que se coloca o se mide contra ella. */
export function usePublishedHeight(root: Ref<HTMLElement | null>, variable: `--${string}`) {
  const style = document.documentElement.style;
  let observer: ResizeObserver | null = null;

  onMounted(() => {
    const el = root.value;
    if (!el) return;
    const publish = () =>
      style.setProperty(variable, `${Math.ceil(el.getBoundingClientRect().height)}px`);
    publish();
    if (typeof ResizeObserver !== "function") return;
    observer = new ResizeObserver(publish);
    observer.observe(el);
  });
  onBeforeUnmount(() => {
    observer?.disconnect();
    style.removeProperty(variable);
  });
}
