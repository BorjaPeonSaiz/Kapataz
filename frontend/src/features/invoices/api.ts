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
export type Movement = S["MovementOut"];
export type MovementBody = S["MovementIn"];
export type PaymentMethod = MovementBody["method"];
export type Claim = S["ClaimOut"];
export type InvoiceEvent = S["InvoiceEventOut"];
export type ExportSummary = S["InvoiceBookOut"];
export type ExportFormat = S["InvoiceBookFormat"];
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

/** Fallo de un cobro: lleva lo que queda (`pending`) o lo que hay que devolver (`refundable`). */
export type MovementFailure = ApiFailure & { pending?: string; refundable?: string };

/** Apunta un cobro o una devolución (D6). Los topes los pone el servidor (RN-F-10). */
export async function registerMovement(
  id: string,
  body: MovementBody,
): Promise<{ ok: true; data: Invoice } | MovementFailure> {
  try {
    const r = await api.POST("/api/invoices/{invoice_id}/payments", {
      params: { path: { invoice_id: id } },
      body,
    });
    if (r.response.ok && r.data) return { ok: true, data: r.data };
    const f: MovementFailure = failure(r.response.status, r.error);
    const extra = (r.error ?? {}) as { pending?: unknown; refundable?: unknown };
    if (typeof extra.pending === "string") f.pending = extra.pending;
    if (typeof extra.refundable === "string") f.refundable = extra.refundable;
    return f;
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}

/** Anula un cobro o una devolución: sigue a la vista, pero deja de contar. */
export function voidMovement(id: string, paymentId: string): Promise<ApiResult<Invoice>> {
  return call(() =>
    api.POST("/api/invoices/{invoice_id}/payments/{payment_id}/void", {
      params: { path: { invoice_id: id, payment_id: paymentId } },
    }),
  );
}

/** Texto para reclamar lo vencido. No se guarda ni sale de la app sin que el usuario lo envíe. */
export function getClaim(id: string): Promise<ApiResult<Claim>> {
  return call(() =>
    api.GET("/api/invoices/{invoice_id}/claim", { params: { path: { invoice_id: id } } }),
  );
}

/** Historial de la factura y de las que comparten su saldo, del más reciente (RF-FA-08). */
export function getInvoiceHistory(id: string): Promise<ApiResult<{ items: InvoiceEvent[] }>> {
  return call(() =>
    api.GET("/api/invoices/{invoice_id}/history", { params: { path: { invoice_id: id } } }),
  );
}

// --- Facturar un presupuesto por fases (docs/08 §8.3) ----------------------------------------

export type QuoteBilling = S["QuoteBillingOut"];
export type BillingPhase = S["QuotePhaseOut"];
export type PhaseReason = NonNullable<BillingPhase["reason"]>;
export type BillingLine = S["QuoteLineBillingOut"];
export type QuoteInvoiceBody =
  S["QuoteFullIn"] | S["QuoteAdvanceIn"] | S["QuoteProgressIn"] | S["QuoteFinalIn"];
export type FinalPhase = NonNullable<Invoice["final"]>;

/** Fallo que trae un código: el motivo de una fase o de una corrección que no se puede preparar. */
export type ReasonFailure = ApiFailure & { reason?: string; extraVat?: string };

async function withReason<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<{ ok: true; data: T } | ReasonFailure> {
  try {
    const r = await run();
    if (r.response.ok && r.data !== undefined) return { ok: true, data: r.data };
    const f: ReasonFailure = failure(r.response.status, r.error);
    const extra = (r.error ?? {}) as { reason?: unknown; extra_vat?: unknown };
    if (typeof extra.reason === "string") f.reason = extra.reason;
    if (typeof extra.extra_vat === "string") f.extraVat = extra.extra_vat;
    return f;
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}

/** Lo facturado de un presupuesto y qué fase se puede preparar ahora. */
export function getQuoteBilling(quoteId: string): Promise<ApiResult<QuoteBilling>> {
  return call(() =>
    api.GET("/api/quotes/{quote_id}/billing", { params: { path: { quote_id: quoteId } } }),
  );
}

/** Prepara la completa o una fase. Salen dos borradores si lo que se vende va aparte (D8). */
export function invoiceQuote(quoteId: string, body: QuoteInvoiceBody) {
  return withReason(() =>
    api.POST("/api/quotes/{quote_id}/invoices", { params: { path: { quote_id: quoteId } }, body }),
  );
}

/** «Dar la obra por facturada» con el borrador de la final a 0,00 € (E3). */
export function closeQuoteBilling(quoteId: string, body: S["QuoteCloseBillingIn"]) {
  return withReason(() =>
    api.POST("/api/quotes/{quote_id}/close-billing", {
      params: { path: { quote_id: quoteId } },
      body,
    }),
  );
}

/** Las rectificativas de una obra facturada de más, desde el borrador de la final. */
export function correctOverbilling(finalDraftId: string, lockVersion: number) {
  return withReason(() =>
    api.POST("/api/invoices/{invoice_id}/overbilling-corrections", {
      params: { path: { invoice_id: finalDraftId } },
      body: { lock_version: lockVersion },
    }),
  );
}

// --- Corregir una factura (docs/08 §10.2) ---------------------------------------------------

export type CorrectionOptions = S["CorrectionOptionsOut"];
export type CorrectionCause = S["CorrectionCauseOut"];
export type CorrectableLine = S["CorrectableLineOut"];
export type CorrectionBody =
  S["CorrectDataIn"] | S["CorrectAmountIn"] | S["CorrectVatIn"] | S["CorrectNotDueIn"];

/** Fallo al abrir «Corregir»: con `substitutedBy`, el id de la que la sustituyó. */
export type OptionsFailure = ReasonFailure & { substitutedBy?: string };

export async function getCorrectionOptions(
  id: string,
): Promise<{ ok: true; data: CorrectionOptions } | OptionsFailure> {
  let raw: unknown;
  const r: { ok: true; data: CorrectionOptions } | OptionsFailure = await withReason(async () => {
    const out = await api.GET("/api/invoices/{invoice_id}/corrections", {
      params: { path: { invoice_id: id } },
    });
    raw = out.error;
    return out;
  });
  if (!r.ok) {
    const by = (raw as { substituted_by?: unknown } | undefined)?.substituted_by;
    if (typeof by === "string") r.substitutedBy = by;
  }
  return r;
}

/** Prepara la rectificativa: la clase, el tipo y las diferencias los pone el servidor (E4). */
export function createCorrection(id: string, body: CorrectionBody) {
  return withReason(() =>
    api.POST("/api/invoices/{invoice_id}/corrections", {
      params: { path: { invoice_id: id } },
      body,
    }),
  );
}

/** El motivo y la descripción: lo único que se edita del borrador de una rectificativa. */
export function saveCorrectiveDraft(
  id: string,
  body: S["CorrectiveDraftIn"],
): Promise<ApiResult<Invoice>> {
  return call(() =>
    api.PUT("/api/invoices/{invoice_id}/corrective-draft", {
      params: { path: { invoice_id: id } },
      body,
    }),
  );
}

export type ExportPeriod = { start?: string; end?: string };

/** Cuántas facturas entran en el libro y cuánto suman, antes de descargarlo. */
export function getExportSummary(period: ExportPeriod): Promise<ApiResult<ExportSummary>> {
  return call(() => api.GET("/api/invoices/export/summary", { params: { query: period } }));
}

/** El libro en Excel o CSV, con el nombre que pone el servidor. */
export async function downloadExport(
  period: ExportPeriod,
  format: ExportFormat,
): Promise<ApiResult<{ blob: Blob; filename: string }>> {
  try {
    const r = await api.GET("/api/invoices/export", {
      params: { query: { ...period, format } },
      parseAs: "blob",
    });
    if (r.response.ok && r.data) {
      const blob = r.data as unknown as Blob;
      return { ok: true, data: { blob, filename: attachmentName(r.response, format) } };
    }
    return failure(r.response.status, r.error);
  } catch {
    return { ok: false, status: 0, offline: true };
  }
}

/** El `filename` de `Content-Disposition`; si no viene, uno genérico. */
function attachmentName(response: Response, format: ExportFormat): string {
  const header = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(header);
  return match?.[1] ?? `facturas.${format}`;
}
