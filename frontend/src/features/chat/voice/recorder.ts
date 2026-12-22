// Micrófono y `MediaRecorder` (docs/09-diseno-voz.md §5 y §7). El tiempo, la parada a los 60 s
// y la pestaña oculta los lleva useVoice; aquí solo se graba y se suelta el micrófono.

export type MicrophoneFailure = "denied" | "noDevice" | "busyDevice" | "failed";

export class MicrophoneError extends Error {
  constructor(readonly failure: MicrophoneFailure) {
    super(failure);
    this.name = "MicrophoneError";
  }
}

// Chrome y Edge graban WebM con Opus; Safari, MP4 con AAC.
export const MIME_TYPES = ["audio/webm;codecs=opus", "audio/mp4"] as const;
// Trozos de un segundo: si el navegador corta la pista, se conserva lo grabado hasta entonces.
const TIMESLICE_MS = 1_000;

export interface Recording {
  /** Para, suelta el micrófono y entrega lo grabado; `null` si el navegador no dio datos. */
  stop(): Promise<Blob | null>;
  /** Para y suelta el micrófono sin entregar nada. */
  cancel(): void;
}

function failureOf(error: unknown): MicrophoneFailure {
  const name = error instanceof Error || error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "denied";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "noDevice";
  if (name === "NotReadableError" || name === "AbortError") return "busyDevice";
  return "failed";
}

/**
 * Pide el micrófono (un canal y, si el navegador puede, sin eco ni ruido) y empieza a grabar.
 * `onCut` se llama si el navegador corta la pista por su cuenta (micrófono desconectado,
 * pantalla bloqueada).
 */
export async function startRecording(onCut: () => void): Promise<Recording> {
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch (error) {
    throw new MicrophoneError(failureOf(error));
  }
  const release = () => {
    for (const track of stream.getTracks()) {
      track.onended = null;
      track.stop();
    }
  };

  const mimeType = MIME_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
  let recorder: MediaRecorder;
  try {
    recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    const chunks: Blob[] = [];
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    for (const track of stream.getTracks()) track.onended = onCut;
    recorder.start(TIMESLICE_MS);

    const collected = () =>
      chunks.length > 0 ? new Blob(chunks, { type: recorder.mimeType || mimeType || "" }) : null;

    return {
      stop: () =>
        new Promise<Blob | null>((resolve) => {
          if (recorder.state === "inactive") {
            release();
            resolve(collected());
            return;
          }
          recorder.onstop = () => {
            release();
            resolve(collected());
          };
          recorder.stop();
        }),
      cancel: () => {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        chunks.length = 0;
        if (recorder.state !== "inactive") recorder.stop();
        release();
      },
    };
  } catch {
    release();
    throw new MicrophoneError("failed");
  }
}
