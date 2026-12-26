// Qué tarjeta de línea está abierta y adónde va el foco al añadir, quitar o mover una, o al
// buscar un campo (docs/07 §5.4 y §12). Vale para cualquier editor cuyas tarjetas lleven
// `data-line-key` y cuyos campos lleven `data-field`; el botón de añadir lleva `data-add-line`.
import { nextTick, ref } from "vue";

type LineActions = {
  addLine: () => string;
  removeLine: (key: string) => { next: string | null };
  moveLine: (key: string, delta: -1 | 1) => void;
};

export function useLineCards(draft: LineActions) {
  /** El contenedor del editor: se enlaza con `ref="root"`. */
  const root = ref<HTMLElement | null>(null);
  const openKey = ref<string | null>(null);

  const find = (selector: string) => root.value?.querySelector<HTMLElement>(selector);
  const inputs = (scope: string) => find(`${scope} input, ${scope} textarea, ${scope} select`);
  const cardButton = (key: string) => find(`[data-line-key="${key}"] button`);

  // El campo puede venir de la URL (`?campo=`): entre comillas y escapado, no se lee como selector.
  const fieldScope = (field: string) => `[data-field=${JSON.stringify(field)}]`;

  /** Lleva el foco a un campo que no es de una línea. */
  function focusField(field: string) {
    inputs(fieldScope(field))?.focus();
  }

  function focusLineField(key: string, field: string) {
    inputs(`[data-line-key="${key}"] ${fieldScope(field)}`)?.focus();
  }

  async function openLine(key: string, field?: string) {
    openKey.value = key;
    if (!field) return;
    await nextTick();
    focusLineField(key, field);
  }

  function toggleLine(key: string) {
    openKey.value = openKey.value === key ? null : key;
  }

  async function addLine() {
    await openLine(draft.addLine(), "description");
  }

  async function removeLine(key: string) {
    const { next } = draft.removeLine(key);
    if (openKey.value === key) openKey.value = null;
    await nextTick();
    ((next && cardButton(next)) || find("[data-add-line]"))?.focus();
  }

  async function moveLine(key: string, delta: -1 | 1) {
    draft.moveLine(key, delta);
    await nextTick();
    cardButton(key)?.focus();
  }

  /** Va al primer error: abre su línea o, si no es de una línea, usa `focusData`. */
  async function focusFirstError(
    errors: ReadonlyMap<string, unknown>,
    focusData: (field: string) => Promise<void>,
  ) {
    const first = errors.keys().next().value;
    if (!first) return;
    if (!first.startsWith("line:")) {
      await focusData(first);
      return;
    }
    const [, key = "", field = ""] = first.split(":");
    await openLine(key, field);
  }

  return {
    root,
    openKey,
    focusField,
    focusLineField,
    openLine,
    toggleLine,
    addLine,
    removeLine,
    moveLine,
    focusFirstError,
  };
}
