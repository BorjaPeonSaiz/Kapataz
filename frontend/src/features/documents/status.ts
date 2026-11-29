import type { DocumentStatus } from "./api";

export type StatusTone = "progress" | "warning" | "success" | "draft" | "danger" | "neutral";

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
