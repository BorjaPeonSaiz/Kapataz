import { afterEach, describe, expect, it, vi } from "vitest";
import { encodeWav, mixToMono, SAMPLE_RATE, toWav } from "./wav";

const ascii = (view: DataView, at: number, length: number) =>
  String.fromCharCode(...Array.from({ length }, (_, i) => view.getUint8(at + i)));

describe("wav.ts", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("CA-VO-11: cabecera RIFF/WAVE canónica de 44 bytes, PCM de 16 bits, 16 kHz y un canal req('RF-VO-02')", () => {
    const view = new DataView(encodeWav(new Float32Array(1600)));
    expect(view.byteLength).toBe(44 + 3200);
    expect(ascii(view, 0, 4)).toBe("RIFF");
    expect(view.getUint32(4, true)).toBe(36 + 3200);
    expect(ascii(view, 8, 4)).toBe("WAVE");
    expect(ascii(view, 12, 4)).toBe("fmt ");
    expect(view.getUint32(16, true)).toBe(16);
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // un canal
    expect(view.getUint32(24, true)).toBe(16_000);
    expect(view.getUint32(28, true)).toBe(32_000);
    expect(view.getUint16(32, true)).toBe(2);
    expect(view.getUint16(34, true)).toBe(16);
    expect(ascii(view, 36, 4)).toBe("data");
    expect(view.getUint32(40, true)).toBe(3200);
  });

  it("CA-VO-11: recorta a 60 s exactos; 60 s son 1.920.044 bytes, menos de 2 MiB req('RF-VO-01')", () => {
    const buffer = encodeWav(new Float32Array(SAMPLE_RATE * 61));
    expect(buffer.byteLength).toBe(1_920_044);
    expect(buffer.byteLength).toBeLessThan(2 * 1024 * 1024);
    expect(new DataView(buffer).getUint32(40, true)).toBe(SAMPLE_RATE * 60 * 2);
  });

  it("CA-VO-11: satura las muestras fuera de [-1, 1] y escribe silencio en lugar de NaN req('RF-VO-02')", () => {
    const view = new DataView(encodeWav(new Float32Array([2, -3, 1, -1, 0, 0.5, Number.NaN])));
    const samples = Array.from({ length: 7 }, (_, i) => view.getInt16(44 + i * 2, true));
    expect(samples).toEqual([32767, -32768, 32767, -32768, 0, 16384, 0]);
  });

  it("mezcla los canales en uno con la media de cada muestra req('RF-VO-02')", () => {
    const mono = mixToMono([new Float32Array([1, 0.5, 0]), new Float32Array([0, 0.5, -1])]);
    expect(Array.from(mono)).toEqual([0.5, 0.5, -0.5]);
    const single = new Float32Array([0.25]);
    expect(mixToMono([single])).toBe(single);
    expect(mixToMono([]).length).toBe(0);
  });

  it("decodifica con un contexto de 16 kHz y devuelve el WAV con su duración req('RF-VO-02')", async () => {
    const created: number[] = [];
    const channel = new Float32Array(SAMPLE_RATE * 2).fill(0.1);
    class FakeOfflineContext {
      constructor(_channels: number, _length: number, rate: number) {
        created.push(rate);
      }
      decodeAudioData = vi.fn(async () => ({
        numberOfChannels: 2,
        length: channel.length,
        getChannelData: () => channel,
      }));
    }
    vi.stubGlobal("OfflineAudioContext", FakeOfflineContext);
    const { wav, seconds } = await toWav(new Blob([new Uint8Array([1, 2, 3])]));
    expect(created).toEqual([16_000]);
    expect(seconds).toBe(2);
    expect(wav.type).toBe("audio/wav");
    expect(wav.size).toBe(44 + SAMPLE_RATE * 2 * 2);
  });
});
