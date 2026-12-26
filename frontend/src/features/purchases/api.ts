// Cliente tipado de /api/purchases y /api/suppliers (RF-CM-01 y RF-CM-02). Los totales del periodo
// los calcula el servidor (RN-16): la SPA solo los enseña.
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components, operations } from "@/api/schema";

type S = components["schemas"];

export type Purchase = S["PurchaseSummaryOut"];
export type PurchaseKind = Purchase["kind"];
export type PurchasePage = S["PurchasePageOut"];
export type PurchaseTotals = S["PurchaseTotalsOut"];
export type Supplier = S["SupplierSummaryOut"];

/** Con `from` y `to`, las dos incluidas; sin ninguna, todas las fechas. */
export type PurchaseFilter = {
  supplier_id?: string;
  kind?: PurchaseKind;
  from?: string;
  to?: string;
};

export function listPurchases(
  opts: PurchaseFilter & { cursor?: string; limit?: number } = {},
): Promise<ApiResult<PurchasePage>> {
  const query: NonNullable<operations["list_purchases_api_purchases_get"]["parameters"]["query"]> =
    { ...opts };
  return call(() => api.GET("/api/purchases", { params: { query } }));
}

/** Como mucho 20 (contrato). Sin `q`, los primeros. */
export function searchSuppliers(q: string): Promise<ApiResult<S["SupplierListOut"]>> {
  return call(() => api.GET("/api/suppliers", { params: { query: q ? { q } : {} } }));
}
