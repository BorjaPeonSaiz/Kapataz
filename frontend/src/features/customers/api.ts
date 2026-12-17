// Cliente tipado de /api/customers (RF-CL): búsqueda para el combobox y alta rápida con solo el
// nombre (docs/07 §5.1).
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type CustomerSummary = S["CustomerSummaryOut"];
export type Customer = S["CustomerOut"];

/** Como mucho 20 (contrato). Sin `q`, los primeros. */
export function searchCustomers(q: string): Promise<ApiResult<S["CustomerListOut"]>> {
  return call(() => api.GET("/api/customers", { params: { query: q ? { q } : {} } }));
}

export function createCustomer(body: S["CustomerIn"]): Promise<ApiResult<Customer>> {
  return call(() => api.POST("/api/customers", { body }));
}

export function getCustomer(id: string): Promise<ApiResult<Customer>> {
  return call(() =>
    api.GET("/api/customers/{customer_id}", { params: { path: { customer_id: id } } }),
  );
}

/** Manda los tres datos. 409 `datos-modificados` o `cliente-con-nif-repetido`. */
export function updateCustomer(
  id: string,
  body: S["CustomerUpdateIn"],
): Promise<ApiResult<Customer>> {
  return call(() =>
    api.PUT("/api/customers/{customer_id}", { params: { path: { customer_id: id } }, body }),
  );
}
