import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, type EffectScope } from "vue";
import { flushPromises } from "@vue/test-utils";

const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});
import { online } from "@/lib/online";
import { supportEmail } from "@/lib/support";
import { keepSupportLoaded, RENEW_MS, RETRY_MS } from "./support";

const answer = () => Promise.resolve(Response.json({ email: "soporte@example.com" }));
let scope: EffectScope;

beforeEach(() => {
  scope = effectScope();
  fetchMock.mockReset().mockImplementation(answer);
});
afterEach(() => {
  scope.stop();
  online.value = true;
  supportEmail.value = null;
});

describe("La dirección de soporte al abrir la app (docs/11 §12)", () => {
  it("se pide una vez, también sin sesión req('RF-SA-08')", async () => {
    scope.run(keepSupportLoaded);
    await flushPromises();
    expect(supportEmail.value).toBe("soporte@example.com");
    online.value = false;
    await nextTick();
    online.value = true;
    await flushPromises();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("si el servidor falla, la pide otra vez al rato req('RF-SA-08')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fetchMock.mockResolvedValueOnce(new Response(null, { status: 502 }));
      scope.run(keepSupportLoaded);
      await vi.advanceTimersByTimeAsync(RETRY_MS - 1);
      expect(supportEmail.value).toBeNull();
      await vi.advanceTimersByTimeAsync(1);
      await vi.waitFor(() => expect(supportEmail.value).toBe("soporte@example.com"));
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("abierta durante horas, la renueva al volver a ella req('RF-SA-08')", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      scope.run(keepSupportLoaded);
      await flushPromises();
      fetchMock.mockResolvedValue(Response.json({ email: "otra@example.com" }));
      const back = async () => {
        document.dispatchEvent(new Event("visibilitychange"));
        await flushPromises();
      };
      await back();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      vi.setSystemTime(Date.now() + RENEW_MS);
      await back();
      expect(supportEmail.value).toBe("otra@example.com");
    } finally {
      vi.useRealTimers();
    }
  });

  it("abierta sin conexión, se pide al volver req('RF-SA-08') req('RF-MO-03')", async () => {
    online.value = false;
    scope.run(keepSupportLoaded);
    await flushPromises();
    expect(fetchMock).not.toHaveBeenCalled();
    online.value = true;
    await flushPromises();
    expect(supportEmail.value).toBe("soporte@example.com");
  });
});
