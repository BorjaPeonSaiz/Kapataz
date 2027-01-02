// Cliente tipado de /api/purchases y /api/suppliers (RF-CM-01 y RF-CM-02). Los totales del periodo
// los calcula el servidor (RN-16): la SPA solo los enseña.
import { api } from "@/api/client";
import { call, empty, type ApiResult } from "@/api/result";
import type { components, operations } from "@/api/schema";

type S = components["schemas"];

export type Purchase = S["PurchaseSummaryOut"];
export type PurchaseKind = Purchase["kind"];
export type PurchasePage = S["PurchasePageOut"];
export type PurchaseTotals = S["PurchaseTotalsOut"];
export type Supplier = S["SupplierSummaryOut"];
export type SupplierDetail = S["SupplierDetailOut"];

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

const SUPPLIER = "/api/suppliers/{supplier_id}";
const at = (id: string) => ({ path: { supplier_id: id } });

export function getSupplier(id: string): Promise<ApiResult<SupplierDetail>> {
  return call(() => api.GET(SUPPLIER, { params: at(id) }));
}

/** Manda los tres datos. 409 `datos-modificados` o `proveedor-con-nif-repetido`. */
export function updateSupplier(
  id: string,
  body: S["SupplierUpdateIn"],
): Promise<ApiResult<SupplierDetail>> {
  return call(() => api.PUT(SUPPLIER, { params: at(id), body }));
}

/** Pasa a `id` las compras del otro, que se borra. No se puede deshacer. */
export function mergeSuppliers(
  id: string,
  body: S["SupplierMergeIn"],
): Promise<ApiResult<SupplierDetail>> {
  return call(() => api.POST("/api/suppliers/{supplier_id}/merge", { params: at(id), body }));
}

/** Solo sin compras: con ellas, 409 `proveedor-con-compras`. */
export function deleteSupplier(id: string, lockVersion: number): Promise<ApiResult<null>> {
  return empty(() =>
    api.DELETE(SUPPLIER, { params: { ...at(id), query: { lock_version: lockVersion } } }),
  );
}
