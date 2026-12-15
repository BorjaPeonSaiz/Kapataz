// Cliente tipado de /api/quotes (RF-PR-01 a 06 y 08). Los tipos salen de schema.d.ts, generado
// desde docs/api/openapi.json; aquí no se redeclara nada del contrato. Los importes viajan como
// texto decimal y la SPA no los calcula (RN-02).
import { api } from "@/api/client";
import { call, failure, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type Quote = S["QuoteOut"];
export type QuoteSummary = S["QuoteSummaryOut"];
export type QuotePage = S["QuotePageOut"];
export type QuoteCounts = S["QuoteCountsOut"];
export type QuoteStatus = Quote["status"];
export type QuoteVersion = S["QuoteVersionOut"];
export type QuoteVersionSummary = S["QuoteVersionSummaryOut"];
export type QuoteLine = S["QuoteLineOut"];
export type QuoteLineBody = S["QuoteLineIn"];
export type QuoteSendSummary = S["QuoteSendSummaryOut"];
export type QuoteTotals = S["QuoteTotalsOut"];
export type QuoteDraftBody = S["QuoteDraftIn"];
export type PriceSource = S["PriceSourceOut"];
export type ReplacedProposal = S["ReplacedProposalOut"];
export type RecipientType = NonNullable<QuoteVersion["recipient_type"]>;
export type MissingField = S["MissingDataOut"]["field"];

export function listQuotes(
  opts: { status?: QuoteStatus[]; q?: string; cursor?: string | null; limit?: number } = {},
): Promise<ApiResult<QuotePage>> {
  const query: { status?: QuoteStatus[]; q?: string; cursor?: string; limit?: number } = {};
  if (opts.status?.length) query.status = opts.status;
  if (opts.q) query.q = opts.q;
  if (opts.cursor) query.cursor = opts.cursor;
  if (opts.limit) query.limit = opts.limit;
  return call(() =>
    api.GET("/api/quotes", {
      params: { query },
      // Una repetición por estado (?status=a&status=b), como espera FastAPI.
      querySerializer: { array: { style: "form", explode: true } },
    }),
  );
}

/** Crea el borrador ya numerado (201). El cliente no cambia después (ADR-034). */
export function createQuote(body: S["QuoteCreateIn"]): Promise<ApiResult<Quote>> {
  return call(() => api.POST("/api/quotes", { body }));
}

export function getQuote(id: string): Promise<ApiResult<Quote>> {
  return call(() => api.GET("/api/quotes/{quote_id}", { params: { path: { quote_id: id } } }));
}

export function getQuoteVersion(id: string, version: number): Promise<ApiResult<QuoteVersion>> {
  return call(() =>
    api.GET("/api/quotes/{quote_id}/versions/{version}", {
      params: { path: { quote_id: id, version } },
    }),
  );
}

/** El PDF que genera el servidor, pedido con la sesión: no hay URL pública. No cambia nada. */
export async function getQuotePdf(id: string, version?: number): Promise<ApiResult<Blob>> {
  try {
    const r = await api.GET("/api/quotes/{quote_id}/pdf", {
      params: { path: { quote_id: id }, query: version ? { version } : {} },
      parseAs: "blob",
    });
    if (r.response.ok && r.data) return { ok: true, data: r.data as unknown as Blob };
    return failure(r.response.status, r.error);
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}

/** Lo que enseña la hoja antes de enviar: total, validez si se envía hoy y lo que falta. */
export function getSendSummary(id: string): Promise<ApiResult<QuoteSendSummary>> {
  return call(() =>
    api.GET("/api/quotes/{quote_id}/send-summary", { params: { path: { quote_id: id } } }),
  );
}

export type PriceProposal = S["PriceProposalOut"];

/** Lo que propondría el servidor para un concepto y una unidad. No guarda nada. */
export function getPriceProposal(
  concept: string,
  unit: string | null,
): Promise<ApiResult<PriceProposal>> {
  return call(() =>
    api.GET("/api/prices/proposal", { params: { query: unit ? { concept, unit } : { concept } } }),
  );
}

/** Guarda el contenido completo del borrador. 409 `presupuesto-modificado` si cambió en otro sitio. */
export function saveQuoteDraft(id: string, body: QuoteDraftBody): Promise<ApiResult<Quote>> {
  return call(() =>
    api.PUT("/api/quotes/{quote_id}/draft", { params: { path: { quote_id: id } }, body }),
  );
}

export type QuoteAction = "send" | "revise" | "accept" | "reject" | "discard-version";

/** Acciones con cuerpo `{lock_version}`. */
export function quoteAction(
  id: string,
  action: QuoteAction,
  lockVersion: number,
): Promise<ApiResult<Quote>> {
  const params = { params: { path: { quote_id: id } }, body: { lock_version: lockVersion } };
  switch (action) {
    case "send":
      return call(() => api.POST("/api/quotes/{quote_id}/send", params));
    case "revise":
      return call(() => api.POST("/api/quotes/{quote_id}/revise", params));
    case "accept":
      return call(() => api.POST("/api/quotes/{quote_id}/accept", params));
    case "reject":
      return call(() => api.POST("/api/quotes/{quote_id}/reject", params));
    case "discard-version":
      return call(() => api.POST("/api/quotes/{quote_id}/discard-version", params));
  }
}

export function duplicateQuote(id: string, customerId?: string): Promise<ApiResult<Quote>> {
  return call(() =>
    api.POST("/api/quotes/{quote_id}/duplicate", {
      params: { path: { quote_id: id } },
      body: customerId ? { customer_id: customerId } : {},
    }),
  );
}
