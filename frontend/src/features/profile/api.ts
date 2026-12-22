// Cliente tipado de /api/professional («Mis datos», docs/08 §4). Los tipos salen de schema.d.ts.
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type Professional = S["ProfessionalOut"];
export type ProfessionalBody = S["ProfessionalIn"];

export function getProfessional(): Promise<ApiResult<Professional>> {
  return call(() => api.GET("/api/professional"));
}

/** 409 `datos-modificados` si otro dispositivo guardó antes. */
export function saveProfessional(body: ProfessionalBody): Promise<ApiResult<Professional>> {
  return call(() => api.PUT("/api/professional", { body }));
}
