import type { InjectionKey, Ref } from "vue";
import type { FieldLocation } from "./api";

/** Lo que la revisión sabe de un campo: confianza, posición y número de marca. */
export interface FieldInfo {
  doubtful: boolean;
  n: number | null;
  location: FieldLocation | null;
}

export interface ReviewContext {
  infos: Ref<Record<string, FieldInfo>>;
  errors: Ref<Record<string, string>>;
  readonly: Ref<boolean>;
  showInPdf: (path: string) => void;
  focused: (path: string) => void;
}

export const REVIEW_CONTEXT: InjectionKey<ReviewContext> = Symbol("review-context");
