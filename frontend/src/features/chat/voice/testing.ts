// Micrófono y MediaRecorder falsos para las pruebas de la voz (solo los usan las pruebas).
import { vi } from "vitest";

export class FakeMediaRecorder {
  static supported: readonly string[] = ["audio/webm;codecs=opus", "audio/mp4"];
  static last: FakeMediaRecorder | null = null;
  static isTypeSupported(type: string) {
    return FakeMediaRecorder.supported.includes(type);
  }

  state: "inactive" | "recording" = "inactive";
  mimeType: string;
  timeslice: number | undefined;
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;

  constructor(_stream: unknown, options?: { mimeType?: string }) {
    this.mimeType = options?.mimeType ?? "";
    FakeMediaRecorder.last = this;
  }
  start(timeslice?: number) {
    this.state = "recording";
    this.timeslice = timeslice;
  }
  stop() {
    this.state = "inactive";
    queueMicrotask(() => this.onstop?.());
  }
  emitData(data: Blob) {
    this.ondataavailable?.({ data });
  }
}

export interface FakeMicrophone {
  getUserMedia: ReturnType<typeof vi.fn>;
  track: { stop: ReturnType<typeof vi.fn>; onended: ((event: Event) => void) | null };
  recorder: () => FakeMediaRecorder | null;
}

/** Sustituye getUserMedia y MediaRecorder; con `error`, getUserMedia lo lanza. */
export function installFakeMicrophone(
  options: { supported?: readonly string[]; error?: unknown } = {},
): FakeMicrophone {
  FakeMediaRecorder.supported = options.supported ?? ["audio/webm;codecs=opus", "audio/mp4"];
  FakeMediaRecorder.last = null;
  const track = { stop: vi.fn(), onended: null as ((event: Event) => void) | null };
  const getUserMedia = vi.fn(async () => {
    if (options.error) throw options.error;
    return { getTracks: () => [track] };
  });
  vi.stubGlobal("navigator", { ...navigator, mediaDevices: { getUserMedia } });
  vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
  return { getUserMedia, track, recorder: () => FakeMediaRecorder.last };
}
