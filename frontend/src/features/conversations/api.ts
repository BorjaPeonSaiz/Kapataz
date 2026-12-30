import { api } from "@/api/client";
import { call, empty, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];
export type ConversationSummary = S["ConversationSummaryOut"];
export type Conversation = S["ConversationOut"];

/** Una página del listado. No hay recuentos: `useCursorList` los pide. */
export async function listConversations(
  cursor?: string,
): Promise<ApiResult<S["ConversationPageOut"] & { counts: null }>> {
  const r = await call(() => api.GET("/api/conversations", { params: { query: { cursor } } }));
  return r.ok ? { ok: true, data: { ...r.data, counts: null } } : r;
}

const at = (id: string) => ({ params: { path: { conversation_id: id } } });

export const getConversation = (id: string, signal?: AbortSignal) =>
  call(() => api.GET("/api/conversations/{conversation_id}", { ...at(id), signal }));

export const deleteConversation = (id: string) =>
  empty(() => api.DELETE("/api/conversations/{conversation_id}", at(id)));
