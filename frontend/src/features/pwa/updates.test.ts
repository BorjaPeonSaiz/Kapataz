import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** Lo justo de un service worker: jsdom no lo trae. */
class Worker extends EventTarget {
  state = "installing";
  postMessage = vi.fn();
  become(state: string) {
    this.state = state;
    this.dispatchEvent(new Event("statechange"));
  }
}
class Registration extends EventTarget {
  installing: Worker | null = null;
  waiting: Worker | null = null;
  active: Worker | null = null;
  update = vi.fn(async () => undefined);
  /** Empieza a instalarse una versión. */
  find(worker: Worker) {
    this.installing = worker;
    this.dispatchEvent(new Event("updatefound"));
  }
  /** Acaba de instalarse: espera si hay otra activa. */
  async finish() {
    const worker = this.installing!;
    this.installing = null;
    this.waiting = worker;
    worker.become("installed");
    await vi.advanceTimersByTimeAsync(0);
  }
}

let registration: Registration;
let container: EventTarget & { register: ReturnType<typeof vi.fn> };

async function start() {
  vi.resetModules();
  const updates = await import("./updates");
  await updates.startUpdates();
  return updates;
}

beforeEach(() => {
  vi.useFakeTimers();
  registration = new Registration();
  container = Object.assign(new EventTarget(), { register: vi.fn(async () => registration) });
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: container });
});
afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "serviceWorker");
});

describe("versiones nuevas del service worker", () => {
  it("la primera instalación no es una versión nueva req('RF-MO-04')", async () => {
    const { updateReady } = await start();
    registration.find(new Worker());
    await registration.finish();
    expect(updateReady.value).toBe(false);
  });

  it("avisa cuando la nueva está lista, y no la activa sola req('RF-MO-04')", async () => {
    registration.active = new Worker();
    const { updateReady } = await start();
    const next = new Worker();
    registration.find(next);
    expect(updateReady.value).toBe(false);
    await registration.finish();
    expect(updateReady.value).toBe(true);
    expect(next.postMessage).not.toHaveBeenCalled();
  });

  it("avisa también si ya se estaba instalando al abrir req('RF-MO-04')", async () => {
    registration.active = new Worker();
    registration.installing = new Worker();
    const { updateReady } = await start();
    expect(updateReady.value).toBe(false);
    await registration.finish();
    expect(updateReady.value).toBe(true);
  });

  it("recargar con lo último busca la versión, la espera y la activa req('RF-MO-04') req('RNF-01')", async () => {
    registration.active = new Worker();
    const { page, reloadLatest } = await start();
    const reload = vi.spyOn(page, "reload").mockImplementation(() => undefined);
    const next = new Worker();
    registration.update.mockImplementation(async () => registration.find(next) as undefined);
    void reloadLatest();
    await vi.advanceTimersByTimeAsync(1_000);
    expect(reload).not.toHaveBeenCalled();
    await registration.finish();
    expect(next.postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
    container.dispatchEvent(new Event("controllerchange"));
    await vi.advanceTimersByTimeAsync(0);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("si no la encuentra, recarga igual req('RNF-08')", async () => {
    const { page, reloadLatest } = await start();
    const reload = vi.spyOn(page, "reload").mockImplementation(() => undefined);
    registration.update.mockRejectedValue(new TypeError("offline"));
    await reloadLatest();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("avisa si ya esperaba al abrir la app req('RF-MO-04')", async () => {
    registration.active = new Worker();
    registration.waiting = new Worker();
    expect((await start()).updateReady.value).toBe(true);
  });

  it("si la activa otra pestaña, esta solo avisa req('RF-MO-04')", async () => {
    const { page, updateReady } = await start();
    const replace = vi.spyOn(page, "replace").mockImplementation(() => undefined);
    container.dispatchEvent(new Event("controllerchange"));
    expect(updateReady.value).toBe(true);
    expect(replace).not.toHaveBeenCalled();
  });

  it("al actualizar la activa y espera a que tome el control req('RF-MO-04')", async () => {
    registration.active = new Worker();
    registration.waiting = new Worker();
    const { activateUpdate } = await start();
    const done = vi.fn();
    void activateUpdate().then(done);
    await vi.advanceTimersByTimeAsync(100);
    expect(registration.waiting.postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
    expect(done).not.toHaveBeenCalled();
    container.dispatchEvent(new Event("controllerchange"));
    await vi.advanceTimersByTimeAsync(0);
    expect(done).toHaveBeenCalled();
  });

  it("si nadie contesta, no se queda esperando req('RF-MO-04')", async () => {
    registration.waiting = new Worker();
    const { activateUpdate } = await start();
    const done = vi.fn();
    void activateUpdate().then(done);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(done).toHaveBeenCalled();
  });

  it("abierta mucho tiempo, busca una versión cada hora como mucho req('RF-MO-04')", async () => {
    await start();
    document.dispatchEvent(new Event("visibilitychange"));
    expect(registration.update).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60 * 60 * 1000);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(registration.update).toHaveBeenCalledTimes(1);
  });

  it("sin service worker, o si no se puede registrar, la app sigue req('RNF-08')", async () => {
    container.register.mockRejectedValue(new Error("SecurityError"));
    const { activateUpdate, updateReady } = await start();
    await activateUpdate();
    expect(updateReady.value).toBe(false);
    Reflect.deleteProperty(navigator, "serviceWorker");
    await expect(start()).resolves.toBeDefined();
  });
});
