import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import ChatNotice, { type NoticeKind } from "./ChatNotice.vue";
import { PERIOD_END } from "./testing";

async function mountNotice(kind: NoticeKind, extra: Record<string, unknown> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:p(.*)*", component: { template: "<div />" } }],
  });
  await router.push("/");
  return mount(ChatNotice, { props: { kind, ...extra }, global: { plugins: [router] } });
}

describe("avisos del chat", () => {
  it("CA-CH-08: el límite es un aviso warning con la fecha y un enlace a Documentos req('RF-UC-02')", async () => {
    const w = await mountNotice("limit", { periodEnd: PERIOD_END });
    expect(w.attributes("role")).toBe("status");
    expect(w.classes()).toContain("bg-warning-bg");
    expect(w.text()).toContain("Has llegado al límite de IA de este mes");
    expect(w.text()).toContain("hasta el 1 de enero de 2027");
    const link = w.get("a");
    expect(link.attributes("href")).toBe("/documentos");
    expect(link.text()).toBe("Ir a Documentos");
    expect(w.find("button").exists()).toBe(false);
  });

  it("el límite sin fecha dice «hasta que se renueve» req('RF-UC-02')", async () => {
    const w = await mountNotice("limit");
    expect(w.text()).toContain("hasta que se renueve");
  });

  it("CA-CH-09: no disponible es warning, no interrumpe y ofrece reintentar req('RNF-08')", async () => {
    const w = await mountNotice("unavailable");
    expect(w.attributes("role")).toBe("status");
    expect(w.text()).toContain("El asistente no está disponible ahora mismo");
    expect(w.text()).toContain("Todo lo demás funciona con normalidad.");
    await w.get("button").trigger("click");
    expect(w.emitted("retry")).toHaveLength(1);
  });

  it("CA-CH-11: sin conexión dice que no se ha enviado nada req('RNF-08')", async () => {
    const w = await mountNotice("offline");
    expect(w.text()).toContain("No hay conexión");
    expect(w.text()).toContain("No se ha enviado nada.");
    expect(w.find("button").exists()).toBe(true);
  });

  it("otro fallo es un error que interrumpe, con el texto por código y no el del servidor req('RNF-08')", async () => {
    const w = await mountNotice("failure");
    expect(w.attributes("role")).toBe("alert");
    expect(w.text()).toContain("Algo ha ido mal por nuestra parte");
    expect(w.text()).toContain("Inténtalo de nuevo; si sigue igual, escríbenos.");
  });

  it("un código desconocido enseña el detalle del servidor req('RNF-08')", async () => {
    const w = await mountNotice("failure", { detail: "Texto del servidor" });
    expect(w.text()).toContain("Texto del servidor");
  });

  it("CA-CH-13: suscripción terminada, sin acciones req('RF-UC-02')", async () => {
    const w = await mountNotice("subscription");
    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(w.text()).toContain("Puedes ver tus documentos, pero no usar el asistente.");
    expect(w.find("button").exists()).toBe(false);
    expect(w.find("a").exists()).toBe(false);
  });

  it("CA-CH-15/17: el aviso de uso da el porcentaje y la fecha, sin barra ni consultas req('RF-UC-01')", async () => {
    const w = await mountNotice("usage", { percent: 83, periodEnd: PERIOD_END });
    expect(w.attributes("role")).toBe("status");
    expect(w.classes()).toContain("bg-info-bg");
    expect(w.text()).toContain("Has usado el 83 % de tu IA de este mes");
    expect(w.text()).toContain("Se renueva el 1 de enero de 2027.");
    expect(w.find("[role='progressbar']").exists()).toBe(false);
    expect(w.find("progress").exists()).toBe(false);
    expect(w.text()).not.toMatch(/consultas|tokens/i);
  });

  it("CA-CH-16: el aviso de uso se cierra con su botón req('RF-UC-01')", async () => {
    const w = await mountNotice("usage", { percent: 83, periodEnd: PERIOD_END });
    const close = w.get("button");
    expect(close.attributes("aria-label")).toBe("Cerrar el aviso de uso");
    await close.trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
  });

  it("429: aviso warning sin acciones; «en N s» con Retry-After largo req('RNF-16')", async () => {
    const w = await mountNotice("busy", { retryAfter: 42 });
    expect(w.attributes("role")).toBe("status");
    expect(w.classes()).toContain("bg-warning-bg");
    expect(w.text()).toContain("Espera un momento antes de enviar otro mensaje");
    expect(w.text()).toContain("Tu mensaje sigue en el campo: vuelve a enviarlo en 42 s.");
    expect(w.find("button").exists()).toBe(false);
    expect(w.find("a").exists()).toBe(false);
  });

  it("429: «en unos segundos» si el Retry-After es corto o falta req('RNF-16')", async () => {
    for (const extra of [{ retryAfter: 3 }, { retryAfter: null }, {}]) {
      const w = await mountNotice("busy", extra);
      expect(w.text()).toContain("vuelve a enviarlo en unos segundos.");
    }
  });

  it("la conversación caducada es informativa y sin cuerpo req('RF-CO-01')", async () => {
    const w = await mountNotice("gone");
    expect(w.classes()).toContain("bg-info-bg");
    expect(w.text()).toBe("La conversación anterior ya no está disponible. Empezamos una nueva.");
  });
});
