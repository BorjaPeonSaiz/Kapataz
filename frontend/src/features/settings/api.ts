import { api } from "@/api/client";
import { call } from "@/api/result";
import type { components } from "@/api/schema";

export type Usage = components["schemas"]["UsageOut"];

export const getUsage = () => call(() => api.GET("/api/usage"));

/** El commit desplegado (ADR-032); nulo si no se puede saber. */
export async function getVersion(): Promise<string | null> {
  const r = await call(() => api.GET("/api/health"));
  if (!r.ok || !r.data.version) return null;
  return /^[0-9a-f]{40}$/.test(r.data.version) ? r.data.version.slice(0, 7) : r.data.version;
}
