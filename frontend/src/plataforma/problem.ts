// Los errores de la zona (backend/src/kapataz/api/platform_problems.py) y los generales que puede
// devolver. La app de los clientes no los traduce: su JavaScript no nombra la zona (D7).
import type { ApiFailure } from "@/api/result";
import { PROBLEM } from "@/api/problem";

const BASE = "/problemas/";
export const ZONE_PROBLEM = {
  wrongCode: `${BASE}codigo-de-confirmacion-incorrecto`,
  invalidSetting: `${BASE}ajuste-de-plataforma-no-valido`,
  modelNotAllowed: `${BASE}modelo-no-permitido`,
  modelNotReviewed: `${BASE}modelo-sin-revisar`,
  noPreviousModel: `${BASE}sin-modelo-anterior`,
  legalPending: `${BASE}pendientes-legales-sin-confirmar`,
  gone: `${BASE}no-existe-en-la-plataforma`,
  invalidUsage: `${BASE}uso-de-ia-no-valido`,
} as const;

const KEYS: Record<string, string> = {
  ...Object.fromEntries(Object.entries(ZONE_PROBLEM).map(([key, type]) => [type, key])),
  [PROBLEM.tooManyAttempts]: "tooManyAttempts",
  [PROBLEM.emailTaken]: "emailTaken",
  [PROBLEM.invalidEmail]: "invalidEmail",
  [PROBLEM.weakPassword]: "weakPassword",
  [PROBLEM.invalidData]: "invalidData",
};

/** La clave de i18n de lo que ha pasado. */
export function problemKey(f: ApiFailure): string {
  if (f.offline) return "problem.offline";
  return `problem.${(f.type && KEYS[f.type]) || "unknown"}`;
}
