// Límites de la grabación (docs/09-diseno-voz.md §3 y §7), comunes al estado del micrófono, a la
// conversión y a las pruebas. Sin dependencias: useVoice lo importa sin cargar el código que graba.

/** Lo más largo que se graba: a los 60 s para sola (RF-VO-01). */
export const MAX_SECONDS = 60;
/** Desde aquí, cuenta atrás y anuncio. */
export const WARN_AT_SECONDS = 50;
/** Menos de esto no se sube. */
export const MIN_SECONDS = 0.5;

/** Chrome y Edge graban WebM con Opus; Safari, MP4 con AAC. */
export const MIME_TYPES = ["audio/webm;codecs=opus", "audio/mp4"] as const;
