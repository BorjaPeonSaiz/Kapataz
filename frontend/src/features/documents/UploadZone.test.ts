import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({ uploadDocuments: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import UploadZone from "./UploadZone.vue";
import { summary } from "./testing";

async function mountZone() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  return mount(UploadZone, { global: { plugins: [router] } });
}

async function pick(w: Awaited<ReturnType<typeof mountZone>>, files: File[]) {
  const input = w.get('[data-testid="file-input"]');
  Object.defineProperty(input.element, "files", { value: files, configurable: true });
  await input.trigger("change");
  await flushPromises();
}

const pdf = (name: string) => new File(["%PDF"], name, { type: "application/pdf" });

beforeEach(() => vi.clearAllMocks());

describe("UploadZone", () => {
  it("avisa de que la IA lee el texto antes de subir req('RNF-01')", async () => {
    const w = await mountZone();
    expect(w.get('[data-testid="ai-notice"]').text()).toContain("Claude");
  });

  it("muestra importados, repetidos y rechazados, con su resumen req('RF-IN-01')", async () => {
    // Tres ficheros: dos tandas (2 + 1).
    api.uploadDocuments
      .mockResolvedValueOnce({
        ok: true,
        data: {
          items: [
            { outcome: "imported", filename: "a.pdf", document: summary("N1") },
            {
              outcome: "duplicate",
              filename: "b.pdf",
              existing_document_id: "X9",
              existing_uploaded_at: "2026-11-02T10:00:00Z",
            },
          ],
        },
      })
      .mockResolvedValueOnce({
        ok: true,
        data: {
          items: [
            { outcome: "rejected", filename: "c.pdf", type: PROBLEM.pdfTooLarge, title: "grande" },
          ],
        },
      });
    const w = await mountZone();

    await pick(w, [pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf")]);

    const result = w.get('[data-testid="upload-result"]');
    expect(result.text()).toContain("Subidos 1, repetidos 1, rechazados 1.");
    expect(result.text()).toContain("a.pdf: subido. Ahora se lee.");
    expect(result.text()).toContain("b.pdf ya lo tenías");
    expect(result.text()).toContain("No se ha duplicado");
    expect(result.text()).toContain("c.pdf: pesa más de 20 MB");
    // El duplicado enlaza al documento que ya existe.
    expect(result.get("a").attributes("href")).toBe("/documentos/X9");
    // Solo los importados forman el lote.
    expect(w.emitted("uploaded")).toEqual([[["N1"]]]);
  });

  it("un fichero que no es PDF se rechaza sin llamar al servidor req('RF-IN-01')", async () => {
    const w = await mountZone();

    await pick(w, [new File(["x"], "nota.txt", { type: "text/plain" })]);

    expect(api.uploadDocuments).not.toHaveBeenCalled();
    expect(w.get('[data-testid="upload-result"]').text()).toContain("nota.txt: no es un PDF");
    expect(w.emitted("uploaded")).toBeUndefined();
  });

  it("sube en tandas de 2 ficheros por petición req('RF-IN-01')", async () => {
    api.uploadDocuments.mockResolvedValue({ ok: true, data: { items: [] } });
    const w = await mountZone();

    await pick(
      w,
      Array.from({ length: 5 }, (_, i) => pdf(`f${i}.pdf`)),
    );

    expect(api.uploadDocuments.mock.calls.map((c) => c[0].length)).toEqual([2, 2, 1]);
  });

  it("un 413 pide subir menos documentos y marca los ficheros como no subidos req('RF-IN-01')", async () => {
    api.uploadDocuments.mockResolvedValue({ ok: false, status: 413 });
    const w = await mountZone();

    await pick(w, [pdf("a.pdf")]);

    expect(w.get('[role="alert"]').text()).toContain("Sube menos documentos a la vez");
    expect(w.get('[data-testid="upload-result"]').text()).toContain("a.pdf: no se ha podido subir");
  });

  it("sin suscripción activa avisa a la pantalla para pasar a solo lectura req('RN-12')", async () => {
    api.uploadDocuments.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });
    const w = await mountZone();

    await pick(w, [pdf("a.pdf")]);

    expect(w.emitted("readOnly")).toHaveLength(1);
    expect(w.find('[role="alert"]').exists()).toBe(false);
  });

  it("un corte de red avisa de que no hay conexión req('RF-IN-01')", async () => {
    api.uploadDocuments.mockRejectedValue(new TypeError("fetch failed"));
    const w = await mountZone();

    await pick(w, [pdf("a.pdf")]);

    expect(w.get('[role="alert"]').text()).toContain("Sin conexión");
  });

  describe("429 demasiadas-peticiones", () => {
    const busy = { ok: false, status: 429, type: PROBLEM.tooManyRequests, retryAfter: 30 };
    const imported = {
      ok: true,
      data: { items: [{ outcome: "imported", filename: "a.pdf", document: summary("N1") }] },
    };

    it("reintenta la tanda tras Retry-After y avisa mientras espera req('RF-IN-01')", async () => {
      vi.useFakeTimers();
      try {
        api.uploadDocuments.mockResolvedValueOnce(busy).mockResolvedValueOnce(imported);
        const w = await mountZone();

        await pick(w, [pdf("a.pdf")]);
        expect(api.uploadDocuments).toHaveBeenCalledTimes(1);
        expect(w.text()).toContain("Hay muchas subidas en curso. Seguimos en unos segundos…");

        await vi.advanceTimersByTimeAsync(30_000);
        await flushPromises();

        expect(api.uploadDocuments).toHaveBeenCalledTimes(2);
        expect(w.text()).not.toContain("Seguimos en unos segundos");
        expect(w.emitted("uploaded")).toEqual([[["N1"]]]);
        expect(w.find('[role="alert"]').exists()).toBe(false);
      } finally {
        vi.useRealTimers();
      }
    });

    it("si se agota, la tanda queda como no subida sin el error de red req('RF-IN-01')", async () => {
      vi.useFakeTimers();
      try {
        api.uploadDocuments.mockResolvedValue(busy);
        const w = await mountZone();

        await pick(w, [pdf("a.pdf")]);
        await vi.advanceTimersByTimeAsync(30_000 * 3);
        await flushPromises();

        // El intento inicial más tres reintentos.
        expect(api.uploadDocuments).toHaveBeenCalledTimes(4);
        expect(w.get('[role="alert"]').text()).toContain("Hay demasiadas subidas en curso");
        expect(w.text()).not.toContain("No se ha podido completar la acción");
        expect(w.get('[data-testid="upload-result"]').text()).toContain(
          "a.pdf: no se ha podido subir",
        );
        expect(w.emitted("uploaded")).toBeUndefined();
      } finally {
        vi.useRealTimers();
      }
    });
  });
});
