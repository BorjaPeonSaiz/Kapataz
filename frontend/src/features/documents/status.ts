import type { DocumentStatus, DocumentSummary } from "./api";

export type StatusTone = "progress" | "warning" | "success" | "draft" | "danger" | "neutral";

/** Falló por sus fotos (docs/10 §7): no se reintenta, se repite la foto. */
const PHOTO_FAILURES = new Set<DocumentSummary["failure"]>([
  "photo_unreadable",
  "photo_too_large",
  "photo_invalid",
]);
export const failedByPhoto = (d: Pick<DocumentSummary, "status" | "failure">) =>
  d.status === "failed" && PHOTO_FAILURES.has(d.failure);
/** «Repite la foto»: no es un error del usuario ni del sistema (C9). */
export const needsNewPhoto = (d: Pick<DocumentSummary, "status" | "failure">) =>
  d.status === "failed" && d.failure === "photo_unreadable";

/** Color de la insignia de estado de un documento (lista y revisión). */
export function statusTone(status: DocumentStatus | null | undefined): StatusTone {
  switch (status) {
    case "uploaded":
    case "read":
      return "progress";
    case "needs_review":
      return "warning";
    case "ready":
      return "success";
    case "excluded":
      return "draft";
    case "failed":
      return "danger";
    default:
      return "neutral";
  }
}
