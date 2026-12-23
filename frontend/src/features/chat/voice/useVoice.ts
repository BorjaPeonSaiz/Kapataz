// Estados del micrófono del chat (docs/09-diseno-voz.md §3): grabar, preparar, subir, consultar
// cada segundo y cancelar. El código que graba, convierte y llama a la API se carga al pulsar
// «Dictar» la primera vez (engine.ts, CA-VO-13); aquí solo se importan sus tipos.
import { computed, getCurrentInstance, onBeforeUnmount, ref, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { useSessionStore } from "@/stores/session";
import { MAX_SECONDS, MIN_SECONDS, WARN_AT_SECONDS } from "./limits";
import type { Recording } from "./recorder";
import type { TranscriptionOut, VoiceFailure } from "./transcription";

type Engine = typeof import("./engine");

export type VoicePhase = "idle" | "permission" | "recording" | "uploading" | "queued" | "running";

/** Lo que dice el aviso de la voz en la zona de avisos del chat (docs/09 §5 y §6). */
export type VoiceAlert =
  | { kind: "permission" | "noDevice" | "busyDevice" | "tooShort" | "cut" }
  | { kind: "offline" | "notUnderstood" | "failed" | "prepareFailed" | "inProgress" }
  | { kind: "dailyLimit" | "gone" }
  | { kind: "tooMany" | "busy"; seconds: number };

const POLL_MS = 1_000;
const SLOW_MS = 20_000;
const TICK_MS = 250;
// Lo que espera `dispose` al `DELETE` antes de dejar seguir (cerrar sesión, CA-VO-10).
const CANCEL_WAIT_MS = 2_000;

export interface VoiceHooks {
  /** Texto transcrito, para añadirlo al campo. */
  onText: (text: string) => void;
  /** Frase para la región `role="status"` del chat. */
  announce: (text: string) => void;
  /** El servidor dice que no hay chat (CA-VO-21): el chat pasa a ese estado. */
  onBlocked: (kind: "limit" | "subscription", periodEnd: string | null) => void;
  /** Al cancelar o con un error, el foco vuelve al botón (docs/09 §8). */
  focusButton: () => void;
}

/** El navegador puede grabar: sin esto no se pinta el botón (CA-VO-03). */
export function canRecord(): boolean {
  return (
    typeof window !== "undefined" &&
    window.isSecureContext === true &&
    typeof navigator.mediaDevices?.getUserMedia === "function" &&
    typeof window.MediaRecorder === "function"
  );
}

/** Añade lo dictado detrás de lo escrito, con un espacio si hace falta (CA-VO-15). */
export function appendDictation(draft: string, text: string): string {
  const dictated = text.trim();
  if (!draft || /\s$/.test(draft)) return draft + dictated;
  return `${draft} ${dictated}`;
}

function micNotice(engine: Engine | null, error: unknown): VoiceAlert {
  if (engine && error instanceof engine.MicrophoneError) {
    switch (error.failure) {
      case "denied":
        return { kind: "permission" };
      case "noDevice":
        return { kind: "noDevice" };
      case "busyDevice":
        return { kind: "busyDevice" };
    }
  }
  return { kind: "prepareFailed" };
}

export function useVoice(hooks: VoiceHooks) {
  const { t } = useI18n();
  const session = useSessionStore();

  const phase = ref<VoicePhase>("idle");
  const elapsed = ref(0);
  const slow = ref(false);
  const notice = ref<VoiceAlert | null>(null);
  // El WAV solo se guarda para reintentar una subida que falló por la red (V4).
  const audio = shallowRef<Blob | null>(null);

  const remaining = computed(() =>
    phase.value === "recording" && elapsed.value >= WARN_AT_SECONDS
      ? Math.max(0, MAX_SECONDS - elapsed.value)
      : null,
  );
  /** La franja ocupa el sitio del campo (V2). Pidiendo permiso, aún no. */
  const active = computed(() => phase.value !== "idle" && phase.value !== "permission");
  const canRetry = computed(() => notice.value?.kind === "offline" && audio.value !== null);

  let engine: Engine | null = null;
  let recording: Recording | null = null;
  // Sube con cada tanda nueva o cancelada: lo que llegue de una anterior se ignora.
  let run = 0;
  let startedAt = 0;
  let warned = false;
  let transcriptionId: string | null = null;
  let tick: ReturnType<typeof setInterval> | null = null;
  let autoStop: ReturnType<typeof setTimeout> | null = null;
  let poll: ReturnType<typeof setTimeout> | null = null;
  let slowTimer: ReturnType<typeof setTimeout> | null = null;

  function stopRecordingTimers() {
    if (tick) clearInterval(tick);
    if (autoStop) clearTimeout(autoStop);
    tick = autoStop = null;
    document.removeEventListener("visibilitychange", onVisibility);
  }

  function clearTimers() {
    stopRecordingTimers();
    if (poll) clearTimeout(poll);
    if (slowTimer) clearTimeout(slowTimer);
    poll = slowTimer = null;
    slow.value = false;
  }

  function onTick() {
    elapsed.value = Math.min(MAX_SECONDS, Math.floor((Date.now() - startedAt) / 1000));
    if (!warned && elapsed.value >= WARN_AT_SECONDS) {
      warned = true;
      hooks.announce(t("chat.voice.announceRemaining"));
    }
  }

  // Pestaña oculta o pantalla bloqueada: se para y se transcribe lo grabado (V5).
  function onVisibility() {
    if (document.visibilityState === "hidden") void stop("hidden");
  }

  /** Vuelve a inactivo con un aviso (o sin él) y el foco en el botón. */
  function finish(next: VoiceAlert | null) {
    clearTimers();
    phase.value = "idle";
    elapsed.value = 0;
    notice.value = next;
    hooks.focusButton();
  }

  function fail(failure: VoiceFailure) {
    transcriptionId = null;
    if (failure.kind !== "offline") audio.value = null;
    switch (failure.kind) {
      case "signedOut":
        void abort();
        session.clear();
        return;
      case "assistant":
        // Sin chat no hay micrófono: el chat enseña su aviso y el botón desaparece.
        finish(failure.block ? null : { kind: "failed" });
        if (failure.block) hooks.onBlocked(failure.block, failure.periodEnd);
        return;
      case "tooMany":
      case "busy":
        finish({ kind: failure.kind, seconds: failure.seconds });
        return;
      default:
        finish({ kind: failure.kind });
    }
  }

  async function start() {
    if (phase.value !== "idle") return;
    notice.value = null;
    audio.value = null;
    const mine = ++run;
    phase.value = "permission";
    let rec: Recording;
    try {
      engine ??= await import("./engine");
      rec = await engine.startRecording(() => void stop("cut"));
    } catch (error) {
      if (mine === run) finish(micNotice(engine, error));
      return;
    }
    if (mine !== run) {
      rec.cancel();
      return;
    }
    recording = rec;
    phase.value = "recording";
    startedAt = Date.now();
    elapsed.value = 0;
    warned = false;
    tick = setInterval(onTick, TICK_MS);
    autoStop = setTimeout(() => void stop("auto"), MAX_SECONDS * 1000);
    document.addEventListener("visibilitychange", onVisibility);
    hooks.announce(t("chat.voice.announceRecording"));
  }

  async function stop(reason: "user" | "auto" | "hidden" | "cut" = "user") {
    if (phase.value !== "recording" || !recording || !engine) return;
    const rec = recording;
    recording = null;
    stopRecordingTimers();
    phase.value = "uploading";
    const mine = run;
    const blob = await rec.stop();
    if (mine !== run) return;
    if (!blob) {
      finish({ kind: reason === "hidden" || reason === "cut" ? "cut" : "tooShort" });
      return;
    }
    let prepared: { wav: Blob; seconds: number };
    try {
      prepared = await engine.toWav(blob);
    } catch {
      if (mine === run) finish({ kind: "prepareFailed" });
      return;
    }
    if (mine !== run) return;
    if (prepared.seconds < MIN_SECONDS) {
      finish({ kind: "tooShort" });
      return;
    }
    audio.value = prepared.wav;
    await upload(mine);
  }

  async function upload(mine: number) {
    if (!engine || !audio.value) return;
    phase.value = "uploading";
    const result = await engine.uploadAudio(audio.value);
    if (mine !== run) {
      // Se canceló mientras subía: que no se transcriba para nada.
      if (result.ok) void engine.cancelTranscription(result.data.id);
      return;
    }
    if (!result.ok) {
      fail(result.failure);
      return;
    }
    transcriptionId = result.data.id;
    follow(result.data, mine);
  }

  function follow(out: TranscriptionOut, mine: number) {
    if (out.status === "done") {
      done(out.text ?? "");
      return;
    }
    if (out.status === "failed") {
      fail({ kind: out.code === "no-se-ha-entendido" ? "notUnderstood" : "failed" });
      return;
    }
    if (phase.value !== out.status && out.status === "queued") {
      hooks.announce(t("chat.voice.announceQueued"));
    }
    phase.value = out.status;
    slowTimer ??= setTimeout(() => {
      slow.value = true;
    }, SLOW_MS);
    poll = setTimeout(() => void check(mine), POLL_MS);
  }

  async function check(mine: number) {
    poll = null;
    if (!engine || !transcriptionId) return;
    const result = await engine.fetchTranscription(transcriptionId);
    if (mine !== run) return;
    if (result.ok) {
      follow(result.data, mine);
      return;
    }
    // Un corte de red al consultar no es el final: se sigue preguntando.
    if (result.failure.kind === "offline") {
      poll = setTimeout(() => void check(mine), POLL_MS);
      return;
    }
    if (result.failure.kind !== "gone") void engine.cancelTranscription(transcriptionId);
    fail(result.failure);
  }

  function done(text: string) {
    transcriptionId = null;
    audio.value = null;
    clearTimers();
    phase.value = "idle";
    elapsed.value = 0;
    if (!text.trim()) {
      finish({ kind: "notUnderstood" });
      return;
    }
    hooks.onText(text);
    hooks.announce(t("chat.voice.announceDone"));
  }

  /**
   * Suelta el micrófono, deja de consultar y cancela en el servidor; sin avisos ni foco.
   * Devuelve el `DELETE`, que nunca falla (sin red, el servidor la caduca igualmente).
   */
  function abort(): Promise<void> {
    run++;
    clearTimers();
    recording?.cancel();
    recording = null;
    const cancelled =
      transcriptionId && engine ? engine.cancelTranscription(transcriptionId) : Promise.resolve();
    transcriptionId = null;
    audio.value = null;
    phase.value = "idle";
    elapsed.value = 0;
    return cancelled;
  }

  /** Botón: empieza o para. Ocupado, no hace nada. */
  function press() {
    if (phase.value === "idle") void start();
    else if (phase.value === "recording") void stop("user");
  }

  /** «Cancelar» y Escape: nada se sube y el campo no cambia (CA-VO-07 y CA-VO-16). */
  function cancel() {
    if (phase.value === "idle") return;
    void abort();
    hooks.focusButton();
  }

  /** «Volver a intentarlo» tras un fallo de red: el mismo audio, sin grabar otra vez (V4). */
  function retry() {
    if (phase.value !== "idle" || !audio.value) return;
    // El aviso, con el botón enfocado, desaparece: el foco vuelve al micrófono (CA-VO-23).
    notice.value = null;
    hooks.focusButton();
    void upload(++run);
  }

  /** Se retira al volver a dictar, al escribir o al enviar; el audio guardado se suelta. */
  function dismissNotice() {
    notice.value = null;
    audio.value = null;
  }

  /**
   * Al salir del chat o cerrar sesión se cancela todo (V5, CA-VO-10). La promesa acaba con el
   * `DELETE` o a los 2 s: cerrar sesión la espera para que no salga ya sin sesión.
   */
  function dispose(): Promise<void> {
    const cancelled = abort();
    notice.value = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const limit = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, CANCEL_WAIT_MS);
    });
    return Promise.race([cancelled, limit]).finally(() => clearTimeout(timer));
  }

  if (getCurrentInstance()) onBeforeUnmount(() => void dispose());

  return {
    phase,
    elapsed,
    remaining,
    slow,
    notice,
    active,
    canRetry,
    press,
    cancel,
    retry,
    dismissNotice,
    dispose,
  };
}
