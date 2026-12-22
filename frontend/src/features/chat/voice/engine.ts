// Lo que useVoice carga al pulsar «Dictar» por primera vez (import() dinámico): no suma al JS
// inicial (CA-VO-13).
export { MicrophoneError, startRecording } from "./recorder";
export { cancelTranscription, fetchTranscription, uploadAudio } from "./transcription";
export { toWav } from "./wav";
