import { afterEach, describe, expect, it, vi } from "vitest";
import { installFakeMicrophone } from "./testing";
import { MicrophoneError, startRecording } from "./recorder";

describe("recorder.ts", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("pide un canal con eco y ruido suprimidos, y graba en el primer formato admitido req('RF-VO-01')", async () => {
    const mic = installFakeMicrophone({ supported: ["audio/mp4"] });
    const rec = await startRecording(() => {});
    expect(mic.getUserMedia).toHaveBeenCalledWith({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    expect(mic.recorder()!.mimeType).toBe("audio/mp4");
    expect(mic.recorder()!.timeslice).toBe(1000);
    rec.cancel();
  });

  it("al parar, entrega lo grabado y suelta el micrófono req('RF-VO-01') req('RF-VO-03')", async () => {
    const mic = installFakeMicrophone();
    const rec = await startRecording(() => {});
    mic.recorder()!.emitData(new Blob(["abc"]));
    const blob = await rec.stop();
    expect(blob?.size).toBe(3);
    expect(blob?.type).toBe("audio/webm;codecs=opus");
    expect(mic.track.stop).toHaveBeenCalled();
  });

  it("sin datos del navegador, parar entrega null req('RF-VO-01')", async () => {
    const mic = installFakeMicrophone();
    const rec = await startRecording(() => {});
    expect(await rec.stop()).toBeNull();
    expect(mic.track.stop).toHaveBeenCalled();
  });

  it("CA-VO-07: cancelar suelta las pistas y no entrega nada req('RF-VO-01')", async () => {
    const mic = installFakeMicrophone();
    const rec = await startRecording(() => {});
    mic.recorder()!.emitData(new Blob(["abc"]));
    rec.cancel();
    expect(mic.track.stop).toHaveBeenCalled();
    expect(mic.recorder()!.state).toBe("inactive");
  });

  it("si el navegador corta la pista, avisa req('RF-VO-01')", async () => {
    const mic = installFakeMicrophone();
    const onCut = vi.fn();
    await startRecording(onCut);
    mic.track.onended?.(new Event("ended"));
    expect(onCut).toHaveBeenCalledOnce();
  });

  it("CA-VO-18: traduce los errores del permiso y del dispositivo req('RF-VO-01')", async () => {
    const cases: Array<[string, string]> = [
      ["NotAllowedError", "denied"],
      ["SecurityError", "denied"],
      ["NotFoundError", "noDevice"],
      ["NotReadableError", "busyDevice"],
      ["TypeError", "failed"],
    ];
    for (const [name, failure] of cases) {
      installFakeMicrophone({ error: new DOMException("x", name) });
      const error = await startRecording(() => {}).catch((e: unknown) => e);
      expect(error).toBeInstanceOf(MicrophoneError);
      expect((error as MicrophoneError).failure).toBe(failure);
    }
  });
});
