// Cliente tipado de /api/invoices (RF-FA-01 a 03, 06, 09 y 14). Los tipos salen de schema.d.ts,
// generado desde docs/api/openapi.json; aquí no se redeclara nada del contrato. Los importes viajan
// como texto decimal y la SPA no los calcula (RN-02).
import { api } from "@/api/client";
import { call, failure, type ApiFailure, type ApiResult } from "@/api/result";
import type { components, operations } from "@/api/schema";

type S = components["schemas"];

export type Invoice = S["InvoiceOut"];
export type InvoiceSummary = S["InvoiceSummaryOut"];
export type InvoicePage = S["InvoicePageOut"];
export type InvoiceCounts = S["InvoiceCountsOut"];
export type InvoiceLine = S["InvoiceLineOut"];
export type InvoiceLineBody = S["InvoiceLineIn"];
export type InvoiceDraftBody = S["InvoiceDraftIn"];
export type InvoiceTotals = S["InvoiceTotalsOut"];
export type IssueSummary = S["IssueSummaryOut"];
export type Balance = S["BalanceOut"];
export type Overdue = S["OverdueOut"];
export type InvoiceWarning = Invoice["warnings"][number];
export type IssueMissing = Invoice["missing"][number];
export type InvoiceRecipient = NonNullable<Invoice["recipient_type"]>;
export type InvoicePhase = NonNullable<Invoice["phase"]>;
type ListQuery = NonNullable<operations["list_invoices_api_invoices_get"]["parameters"]["query"]>;
export type ListState = NonNullable<ListQuery["state"]>;

export function listInvoices(
  opts: { state?: ListState; q?: string; cursor?: string | null } = {},
): Promise<ApiResult<InvoicePage>> {
  const query: ListQuery = {};
  if (opts.state && opts.state !== "all") query.state = opts.state;
  if (opts.q) query.q = opts.q;
  if (opts.cursor) query.cursor = opts.cursor;
  return call(() => api.GET("/api/invoices", { params: { query } }));
}

export function getOverdue(): Promise<ApiResult<Overdue>> {
  return call(() => api.GET("/api/invoices/overdue"));
}

/** Borrador de una factura suelta: no gasta número. */
export function createInvoice(body: S["InvoiceCreateIn"]): Promise<ApiResult<Invoice>> {
  return call(() => api.POST("/api/invoices", { body }));
}

export function getInvoice(id: string): Promise<ApiResult<Invoice>> {
  return call(() =>
    api.GET("/api/invoices/{invoice_id}", { params: { path: { invoice_id: id } } }),
  );
}

/** Sustituye todo el borrador. 409 `factura-modificada` si cambió en otro sitio. */
export function saveInvoiceDraft(id: string, body: InvoiceDraftBody): Promise<ApiResult<Invoice>> {
  return call(() =>
    api.PUT("/api/invoices/{invoice_id}/draft", { params: { path: { invoice_id: id } }, body }),
  );
}

export function deleteInvoiceDraft(id: string, lockVersion: number): Promise<ApiResult<null>> {
  return call(async () => {
    const r = await api.DELETE("/api/invoices/{invoice_id}", {
      params: { path: { invoice_id: id }, query: { lock_version: lockVersion } },
    });
    // 204 sin cuerpo: `settle` espera datos, así que se da un `null` explícito.
    return r.response.ok ? { ...r, data: null } : r;
  });
}

/** Lo que se confirma antes de emitir. No reserva el número. */
export function getIssueSummary(id: string): Promise<ApiResult<IssueSummary>> {
  return call(() =>
    api.GET("/api/invoices/{invoice_id}/issue-summary", { params: { path: { invoice_id: id } } }),
  );
}

/** El fallo de emitir lleva, además, el resumen nuevo (409 `resumen-de-emision-desactualizado`). */
export type IssueFailure = ApiFailure & { summary?: IssueSummary };

export async function issueInvoice(
  id: string,
  body: S["InvoiceIssueIn"],
): Promise<{ ok: true; data: Invoice } | IssueFailure> {
  try {
    const r = await api.POST("/api/invoices/{invoice_id}/issue", {
      params: { path: { invoice_id: id } },
      body,
    });
    if (r.response.ok && r.data) return { ok: true, data: r.data };
    const f: IssueFailure = failure(r.response.status, r.error);
    const summary = (r.error as { summary?: unknown } | undefined)?.summary;
    if (typeof summary === "object" && summary !== null) f.summary = summary as IssueSummary;
    return f;
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}

/** El PDF que genera el servidor, pedido con la sesión. No cambia nada. */
export async function getInvoicePdf(id: string): Promise<ApiResult<Blob>> {
  try {
    const r = await api.GET("/api/invoices/{invoice_id}/pdf", {
      params: { path: { invoice_id: id } },
      parseAs: "blob",
    });
    if (r.response.ok && r.data) return { ok: true, data: r.data as unknown as Blob };
    return failure(r.response.status, r.error);
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}
