import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({
  uploadDocuments: vi.fn(),
  uploadPhotos: vi.fn(),
  getPhotoNotice: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("./photos", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./photos")>()),
  shrinkPhoto: (f: File) => Promise.resolve(f),
}));

import UploadZone from "./UploadZone.vue";
import { api as client } from "@/api/client";
import { online } from "@/lib/online";
import { hasUnsavedWork } from "@/lib/unsavedWork";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useSessionStore } from "@/stores/session";
import { PENDING_NOTICE, testUser } from "@/test/user";
import { summary } from "./testing";

async function mountZone(incoming?: File[]) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: { template: "<div />" } },
      { path: "/documentos/:id", name: "document-review", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  return mount(UploadZone, { props: { incoming }, global: { plugins: [router] } });
}

async function pick(w: Awaited<ReturnType<typeof mountZone>>, files: File[]) {
  const input = w.get('[data-testid="file-input"]');
  Object.defineProperty(input.element, "files", { value: files, configurable: true });
  await input.trigger("change");
  await flushPromises();
}

const pdf = (name: string) => new File(["%PDF"], name, { type: "application/pdf" });

const photo = (name: string) => new File([name], name, { type: "image/jpeg" });
type Zone = Awaited<ReturnType<typeof mountZone>>;
async function uploadSheet(w: Zone) {
  await w.get('[data-testid="sheet-confirm"]').trigger("click");
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:foto");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: false } });
});
afterEach(() => vi.restoreAllMocks());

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

  it("sin conexión no se sube nada, tampoco al soltarlo, y se dice req('RF-MO-03')", async () => {
    const w = await mountZone();
    online.value = false;
    await flushPromises();
    expect(w.get('[data-testid="upload-pdf"]').attributes("aria-disabled")).toBe("true");
    await w
      .get(".border-dashed")
      .trigger("drop", { dataTransfer: { files: [pdf("a.pdf")] } as unknown as DataTransfer });
    await flushPromises();
    online.value = true;
    expect(api.uploadDocuments).not.toHaveBeenCalled();
    expect(w.get("[role='alert']").text()).not.toBe("");
  });

  it("mientras sube, una versión nueva pregunta antes, aunque se salga de la pantalla req('RF-MO-04')", async () => {
    let release: (v: unknown) => void = () => {};
    api.uploadDocuments.mockReturnValue(new Promise((r) => (release = r)));
    const w = await mountZone();
    await pick(w, [pdf("a.pdf")]);
    w.unmount();
    expect(hasUnsavedWork()).toBe(true);
    release({ ok: true, data: { items: [] } });
    await flushPromises();
    expect(hasUnsavedWork()).toBe(false);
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

  it("al soltar PDF y fotos, los PDF se suben y las fotos abren su hoja juntas req('RF-IN-01')", async () => {
    api.uploadDocuments.mockResolvedValue({
      ok: true,
      data: { items: [{ outcome: "imported", filename: "a.pdf", document: summary("N1") }] },
    });
    api.uploadPhotos.mockResolvedValue({
      ok: true,
      data: {
        items: [
          {
            outcome: "imported",
            filename: "Foto del 26-12-2026, 2 hojas",
            document: summary("F1"),
          },
        ],
      },
    });
    const w = await mountZone();
    await w.get(".border-dashed").trigger("drop", {
      dataTransfer: { files: [pdf("a.pdf"), photo("1"), photo("2")] },
    });
    await flushPromises();

    expect(api.uploadDocuments.mock.calls[0]![0].map((f: File) => f.name)).toEqual(["a.pdf"]);
    expect(w.get('[role="dialog"]').text()).toContain("Fotos de este documento (2 de 5)");
    await uploadSheet(w);

    expect(w.find('[role="dialog"]').exists()).toBe(false);
    const result = w.get('[data-testid="upload-result"]').text();
    expect(result).toContain("a.pdf: subido. Ahora se lee.");
    expect(result).toContain("Foto del 26-12-2026, 2 hojas: subido. Ahora se lee.");
    expect(w.emitted("uploaded")).toEqual([[["N1"]], [["F1"]]]);
  });

  it("las fotos hechas en otra pantalla abren la hoja al entrar req('RF-IN-01')", async () => {
    const w = await mountZone([photo("1")]);
    await flushPromises();
    expect(w.get('[role="dialog"]').text()).toContain("(1 de 5)");
  });

  it("unas fotos repetidas y unas que no valen se explican en el resultado req('RF-IN-07')", async () => {
    api.uploadPhotos
      .mockResolvedValueOnce({
        ok: true,
        data: {
          items: [
            {
              outcome: "duplicate",
              filename: "Fotos",
              existing_document_id: "X9",
              existing_uploaded_at: "2026-11-02T10:00:00Z",
            },
          ],
        },
      })
      .mockResolvedValueOnce({ ok: false, status: 415, type: PROBLEM.photoNotAllowed });
    const w = await mountZone([photo("1")]);
    await flushPromises();
    await uploadSheet(w);
    expect(w.get('[data-testid="upload-result"]').text()).toContain(
      "Estas fotos ya las subiste el 02/11/2026",
    );

    const input = w.get('[data-testid="photo-input"]');
    Object.defineProperty(input.element, "files", { value: [photo("2")], configurable: true });
    await input.trigger("change");
    await flushPromises();
    await uploadSheet(w);
    expect(w.get('[data-testid="upload-result"]').text()).toContain(
      "Solo se admiten fotos en JPEG o PNG.",
    );
  });

  it("en el móvil lo primero es la foto, y su campo abre la cámara trasera req('RF-IN-01')", async () => {
    const w = await mountZone();
    const labels = w.findAll('[data-testid^="upload-p"]').map((b) => b.text());
    expect(labels).toEqual(["Hacer foto", "Subir PDF"]);
    expect(w.get('[data-testid="photo-input"]').attributes()).toMatchObject({
      accept: "image/jpeg,image/png",
      capture: "environment",
    });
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

describe("UploadZone y el aviso de IA (docs/11 §4.1)", () => {
  const pending = () => {
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    return useAiNoticeStore();
  };
  const DONE = {
    ok: true,
    data: { items: [{ outcome: "imported", filename: "a.pdf", document: summary("A") }] },
  };

  it("sin aceptarlo no sube el PDF y lo dice req('RNF-01')", async () => {
    const notice = pending();
    const w = await mountZone();
    await pick(w, [pdf("a.pdf")]);
    expect(notice.asking).toBe(true);
    await notice.decline();
    await flushPromises();
    expect(api.uploadDocuments).not.toHaveBeenCalled();
    expect(w.get('[role="alert"]').text()).toContain("No se ha subido nada");
  });

  it("al aceptarlo sube lo que se había elegido req('RNF-01')", async () => {
    const notice = pending();
    api.uploadDocuments.mockResolvedValue(DONE);
    vi.spyOn(client, "PUT").mockResolvedValue({
      data: testUser(),
      response: new Response(null, { status: 200 }),
    } as never);
    const w = await mountZone();
    await pick(w, [pdf("a.pdf")]);
    await notice.accept();
    await flushPromises();
    expect(api.uploadDocuments).toHaveBeenCalledOnce();
    expect(w.emitted("uploaded")).toHaveLength(1);
  });

  it("no pregunta por un fichero que no se va a subir req('RNF-01')", async () => {
    const notice = pending();
    const w = await mountZone();
    await pick(w, [new File(["x"], "nota.txt", { type: "text/plain" })]);
    expect(notice.asking).toBe(false);
    expect(w.text()).toContain("no es un PDF");
  });

  it("al soltar fotos pregunta antes de abrir su hoja req('RNF-01') req('RNF-10')", async () => {
    const notice = pending();
    const w = await mountZone();
    const zone = w.get(".border-dashed");
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: { files: [photo("a.jpg")] } });
    zone.element.dispatchEvent(drop);
    await flushPromises();
    expect(notice.asking).toBe(true);
    expect(w.find('[role="dialog"]').exists()).toBe(false);
  });
});
