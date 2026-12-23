import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import VoiceButton from "./VoiceButton.vue";
import VoiceStrip from "./VoiceStrip.vue";
import type { VoicePhase } from "./useVoice";

/** Todo `animate-*` tiene su alternativa con movimiento reducido. */
function expectReducedMotion(w: VueWrapper) {
  for (const el of w.findAll("*")) {
    const classes = el.classes();
    if (classes.some((c) => c.startsWith("animate-"))) {
      expect(
        classes.some((c) => c === "motion-reduce:animate-none" || c === "motion-reduce:hidden"),
        classes.join(" "),
      ).toBe(true);
    }
  }
}

describe("VoiceButton", () => {
  it("CA-VO-01: mide 56 × 56 px y se llama «Dictar» req('RF-VO-01') req('RNF-10')", () => {
    const w = mount(VoiceButton, { props: { phase: "idle" } });
    expect(w.classes()).toEqual(expect.arrayContaining(["h-14", "w-14", "rounded-full"]));
    expect(w.attributes("aria-label")).toBe("Dictar");
    expect(w.attributes("aria-busy")).toBeUndefined();
    expect(w.find("[data-testid=voice-mic-icon]").exists()).toBe(true);
  });

  it("CA-VO-27: grabando, el icono de parar y su nombre lo distinguen sin color req('RF-VO-01') req('RNF-10')", () => {
    const w = mount(VoiceButton, { props: { phase: "recording" } });
    expect(w.attributes("aria-label")).toBe("Parar y transcribir");
    expect(w.find("[data-testid=voice-stop-icon]").exists()).toBe(true);
    expect(w.find("[data-testid=voice-mic-icon]").exists()).toBe(false);
    expect(w.attributes("aria-pressed")).toBeUndefined();
  });

  it("ocupado, aria-busy, «Transcribiendo» y el clic no hace nada req('RF-VO-01') req('RNF-10')", async () => {
    for (const phase of ["uploading", "queued", "running"] as VoicePhase[]) {
      const w = mount(VoiceButton, { props: { phase } });
      expect(w.find("svg.animate-spin").exists()).toBe(true);
      expect(w.attributes("aria-busy")).toBe("true");
      expect(w.attributes("aria-disabled")).toBe("true");
      expect(w.attributes("aria-label")).toBe("Transcribiendo");
      await w.trigger("click");
      expect(w.emitted("press")).toBeUndefined();
    }
    const asking = mount(VoiceButton, { props: { phase: "permission" } });
    expect(asking.attributes("aria-busy")).toBe("true");
    expect(asking.attributes("aria-label")).toBe("Dictar");
    // docs/09 §3: pidiendo permiso, el micrófono sin rueda.
    expect(asking.find("[data-testid=voice-mic-icon]").exists()).toBe(true);
    expect(asking.find("svg.animate-spin").exists()).toBe(false);
  });

  it("inactivo o grabando, el clic emite press req('RF-VO-01')", async () => {
    for (const phase of ["idle", "recording"] as VoicePhase[]) {
      const w = mount(VoiceButton, { props: { phase } });
      await w.trigger("click");
      expect(w.emitted("press")).toHaveLength(1);
    }
  });

  it("CA-VO-25: con movimiento reducido, ni el anillo late ni la rueda gira req('RNF-10')", () => {
    for (const phase of ["recording", "running"] as VoicePhase[]) {
      expectReducedMotion(mount(VoiceButton, { props: { phase } }));
    }
    expect(
      mount(VoiceButton, { props: { phase: "recording" } })
        .get("[data-testid=voice-ring]")
        .classes(),
    ).toContain("motion-reduce:animate-none");
  });
});

describe("VoiceStrip", () => {
  const strip = (props: Partial<InstanceType<typeof VoiceStrip>["$props"]> = {}) =>
    mount(VoiceStrip, {
      props: { phase: "recording", elapsed: 12, remaining: null, slow: false, ...props },
    });

  it("CA-VO-04: grabando, «Grabando» y el tiempo con cifras tabulares req('RF-VO-01')", () => {
    const w = strip();
    expect(w.text()).toContain("Grabando");
    expect(w.get("[data-testid=voice-clock]").text()).toBe("0:12");
    expect(w.get("[data-testid=voice-clock]").classes()).toContain("tabular-nums");
    expect(w.text()).toContain("Cancelar");
  });

  it("CA-VO-06: en los 10 últimos segundos, la cuenta atrás req('RF-VO-01')", () => {
    expect(strip({ elapsed: 51, remaining: 9 }).text()).toContain("Quedan 9 s");
  });

  it("CA-VO-24: el tiempo no está en ninguna región viva req('RNF-10')", () => {
    const w = strip();
    const clock = w.get("[data-testid=voice-clock]");
    expect(clock.attributes("aria-hidden")).toBe("true");
    expect(w.find("[aria-live]").exists()).toBe(false);
    expect(w.find("[role=status]").exists()).toBe(false);
  });

  it("CA-VO-14 y CA-VO-17: textos de cada estado y el aviso de que tarda req('RF-VO-01')", () => {
    expect(strip({ phase: "uploading" }).text()).toContain("Enviando el audio…");
    expect(strip({ phase: "queued" }).text()).toContain("En cola…");
    expect(strip({ phase: "running" }).text()).toContain("Transcribiendo…");
    expect(strip({ phase: "running" }).text()).not.toContain("Está tardando");
    expect(strip({ phase: "queued", slow: true }).text()).toContain(
      "Está tardando más de lo normal…",
    );
  });

  it("CA-VO-26: la franja se parte en líneas antes que desbordar y «Cancelar» no se esconde req('RNF-10')", () => {
    const w = strip();
    expect(w.classes()).toEqual(expect.arrayContaining(["flex-wrap", "min-w-0"]));
    expect(w.find("button").exists()).toBe(true);
  });

  it("CA-VO-25: sin animaciones req('RNF-10')", () => {
    expectReducedMotion(strip());
    expectReducedMotion(strip({ phase: "running", slow: true }));
  });

  it("«Cancelar» emite cancel req('RF-VO-01')", async () => {
    const w = strip({ phase: "queued" });
    await w.get("button").trigger("click");
    expect(w.emitted("cancel")).toHaveLength(1);
  });
});

describe("carga perezosa", () => {
  it("CA-VO-13: la vista solo importa los tipos del código que graba, convierte y sube req('RF-MO-02')", () => {
    const dir = resolve(process.cwd(), "src/features/chat");
    const sources = [
      readFileSync(resolve(dir, "ChatView.vue"), "utf8"),
      readFileSync(resolve(dir, "voice/useVoice.ts"), "utf8"),
    ];
    for (const source of sources) {
      const statics = [...source.matchAll(/^import (?!type )[^;]*from "(.+)";$/gm)].map(
        (m) => m[1],
      );
      for (const path of statics) {
        expect(path).not.toMatch(/\/(engine|recorder|transcription|wav)$/);
      }
    }
    expect(sources[1]).toContain('await import("./engine")');
  });
});
