import { describe, expect, it } from "vitest";
import { nextTick } from "vue";
import { mount } from "@vue/test-utils";
import { online } from "@/lib/online";
import LoadState from "./LoadState.vue";

const show = (state: "loading" | "offline" | "error") =>
  mount(LoadState, { props: { state, loading: "Cargando tus datos", error: "No ha podido ser." } });

describe("LoadState (docs/11 §13.1)", () => {
  it("mientras carga, el esqueleto y su texto para el lector de pantalla req('RNF-10')", () => {
    const w = show("loading");
    expect(w.attributes("aria-busy")).toBe("true");
    expect(w.get("[role='status']").text()).toBe("Cargando tus datos");
    expect(w.find("button").exists()).toBe(false);
  });

  it("sin conexión no dice que haya fallado; los dos dejan reintentar req('RNF-08')", async () => {
    for (const [state, text] of [
      ["offline", "Sin conexión. Se cargará cuando vuelva."],
      ["error", "No ha podido ser."],
    ] as const) {
      const w = show(state);
      expect(w.text()).toContain(text);
      await w.get("button").trigger("click");
      expect(w.emitted("retry")).toHaveLength(1);
    }
  });

  it("al volver la red se carga solo, y un fallo del servidor no req('RNF-08') req('RF-MO-03')", async () => {
    const offline = show("offline");
    const failed = show("error");
    online.value = false;
    await nextTick();
    online.value = true;
    await nextTick();
    expect(offline.emitted("retry")).toHaveLength(1);
    expect(failed.emitted("retry")).toBeUndefined();
  });
});
