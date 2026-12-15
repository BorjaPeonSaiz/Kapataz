// Cliente tipado de /api/catalog-items (RF-CF-02). Archivar no borra; no hay «eliminar».
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type CatalogItem = S["CatalogItemOut"];
export type CatalogItemBody = S["CatalogItemIn"];
export type CatalogSuggestion = S["CatalogSuggestionOut"];

export function listCatalogItems(
  opts: { archived?: boolean; q?: string } = {},
): Promise<ApiResult<S["CatalogItemListOut"]>> {
  const query: { archived?: boolean; q?: string } = {};
  if (opts.archived) query.archived = true;
  if (opts.q) query.q = opts.q;
  return call(() => api.GET("/api/catalog-items", { params: { query } }));
}

export function createCatalogItem(body: CatalogItemBody): Promise<ApiResult<CatalogItem>> {
  return call(() => api.POST("/api/catalog-items", { body }));
}

export function updateCatalogItem(
  id: string,
  body: CatalogItemBody,
): Promise<ApiResult<CatalogItem>> {
  return call(() =>
    api.PUT("/api/catalog-items/{item_id}", { params: { path: { item_id: id } }, body }),
  );
}

export function archiveCatalogItem(id: string): Promise<ApiResult<CatalogItem>> {
  return call(() =>
    api.POST("/api/catalog-items/{item_id}/archive", { params: { path: { item_id: id } } }),
  );
}

export function restoreCatalogItem(id: string): Promise<ApiResult<CatalogItem>> {
  return call(() =>
    api.POST("/api/catalog-items/{item_id}/restore", { params: { path: { item_id: id } } }),
  );
}

/** Conceptos frecuentes de lo facturado que aún no están en el catálogo (docs/07 §9.4). */
export function listCatalogSuggestions(): Promise<ApiResult<S["CatalogSuggestionListOut"]>> {
  return call(() => api.GET("/api/catalog-items/suggestions"));
}

/** Añade la sugerencia con el precio que calcula el servidor: aquí no va ninguna cifra. */
export function acceptCatalogSuggestion(
  concept: string,
  unit: string,
): Promise<ApiResult<CatalogItem>> {
  return call(() => api.POST("/api/catalog-items/suggestions/accept", { body: { concept, unit } }));
}

/** Descarta la sugerencia para siempre en la cuenta. Responde 204, sin cuerpo. */
export function dismissCatalogSuggestion(
  concept: string,
  unit: string | null,
): Promise<ApiResult<true>> {
  return call(async () => {
    const r = await api.POST("/api/catalog-items/suggestions/dismiss", { body: { concept, unit } });
    return {
      data: r.response.ok ? (true as const) : undefined,
      error: r.error,
      response: r.response,
    };
  });
}
