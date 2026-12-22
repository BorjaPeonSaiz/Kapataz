// Conversión de lo grabado a WAV PCM de 16 bits, 16 kHz y un canal (docs/09-diseno-voz.md §7):
// el único formato que acepta el servidor (RF-VO-02). Sin dependencias.

export const SAMPLE_RATE = 16_000;
export const MAX_SECONDS = 60;
const HEADER_BYTES = 44;
const BYTES_PER_SAMPLE = 2;

/** Media de los canales, muestra a muestra. Un canal se devuelve tal cual. */
export function mixToMono(channels: readonly Float32Array[]): Float32Array {
  if (channels.length === 0) return new Float32Array(0);
  if (channels.length === 1) return channels[0]!;
  const length = Math.min(...channels.map((c) => c.length));
  const mono = new Float32Array(length);
  for (const channel of channels) {
    for (let i = 0; i < length; i++) mono[i]! += channel[i]! / channels.length;
  }
  return mono;
}

/**
 * WAV con la cabecera canónica de 44 bytes. Recorta a `maxSeconds` y satura las muestras fuera
 * de [-1, 1]; una muestra que no es un número se escribe como silencio.
 */
export function encodeWav(
  samples: Float32Array,
  sampleRate: number = SAMPLE_RATE,
  maxSeconds: number = MAX_SECONDS,
): ArrayBuffer {
  const count = Math.min(samples.length, Math.floor(sampleRate * maxSeconds));
  const dataBytes = count * BYTES_PER_SAMPLE;
  const buffer = new ArrayBuffer(HEADER_BYTES + dataBytes);
  const view = new DataView(buffer);
  writeAscii(view, 0, "RIFF");
  view.setUint32(4, HEADER_BYTES - 8 + dataBytes, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true); // tamaño del bloque fmt
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // un canal
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * BYTES_PER_SAMPLE, true);
  view.setUint16(32, BYTES_PER_SAMPLE, true);
  view.setUint16(34, 16, true);
  writeAscii(view, 36, "data");
  view.setUint32(40, dataBytes, true);
  for (let i = 0; i < count; i++) {
    const raw = samples[i]!;
    const s = Number.isNaN(raw) ? 0 : Math.max(-1, Math.min(1, raw));
    view.setInt16(
      HEADER_BYTES + i * BYTES_PER_SAMPLE,
      Math.round(s < 0 ? s * 0x8000 : s * 0x7fff),
      true,
    );
  }
  return buffer;
}

function writeAscii(view: DataView, offset: number, text: string) {
  for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i));
}

/**
 * Decodifica lo que grabó `MediaRecorder` (WebM con Opus o MP4 con AAC) y lo pasa a WAV.
 * `decodeAudioData` de un contexto de 16 kHz ya remuestrea; los canales se mezclan aquí.
 */
export async function toWav(recording: Blob): Promise<{ wav: Blob; seconds: number }> {
  const decoded = await new OfflineAudioContext(1, 1, SAMPLE_RATE).decodeAudioData(
    await recording.arrayBuffer(),
  );
  const channels = Array.from({ length: decoded.numberOfChannels }, (_, i) =>
    decoded.getChannelData(i),
  );
  const samples = mixToMono(channels);
  const kept = Math.min(samples.length, SAMPLE_RATE * MAX_SECONDS);
  return {
    wav: new Blob([encodeWav(samples)], { type: "audio/wav" }),
    seconds: kept / SAMPLE_RATE,
  };
}
