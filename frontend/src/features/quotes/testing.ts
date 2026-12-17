// Datos de prueba comunes de presupuestos y catálogo (solo los usan las pruebas).
import type { CatalogItem } from "@/features/catalog/api";
import type { PriceSource, Quote, QuoteLine, QuoteSummary, QuoteTotals, QuoteVersion } from "./api";

export const QUOTE_ID = "q1111111-1111-4111-8111-111111111111";
export const LINE_ID = "l1111111-1111-4111-8111-111111111111";
export const CUSTOMER_ID = "c1111111-1111-4111-8111-111111111111";

export const source = (over: Partial<PriceSource> = {}): PriceSource => ({
  kind: "none",
  sample_count: null,
  min: null,
  max: null,
  excluded_count: null,
  reference_id: null,
  reference_kind: null,
  reference_number: null,
  ...over,
});

export function line(over: Partial<QuoteLine> = {}): QuoteLine {
  return {
    id: LINE_ID,
    position: 1,
    description: "Punto de luz",
    quantity: "3.0000",
    unit: "ud",
    unit_price: "45.00",
    discount_pct: null,
    is_material: false,
    outside_works: false,
    amount: "135.00",
    price_source: source({ kind: "manual" }),
    replaced_proposal: null,
    ...over,
  };
}

export function totals(over: Partial<QuoteTotals> = {}): QuoteTotals {
  return {
    base: "135.00",
    vat_status: "pending",
    vat_pending_reason: "recipient",
    works_rate: null,
    rate_reasons: [],
    breakdown: [],
    tax: null,
    total: null,
    unpriced_lines: 0,
    material_share_pct: null,
    material_near_limit: false,
    ...over,
  };
}

export function version(over: Partial<QuoteVersion> = {}): QuoteVersion {
  return {
    id: "v1111111-1111-4111-8111-111111111111",
    version: 1,
    state: "draft",
    subject: "Reforma de cocina",
    conditions: null,
    validity_days: 30,
    valid_until: null,
    recipient_type: null,
    dwelling_over_two_years: null,
    created_at: "2026-12-10T10:00:00Z",
    sent_at: null,
    lines: [line()],
    totals: totals(),
    missing_send_data: [{ field: "recipient_type", line_id: null }],
    ...over,
  };
}

export function quote(over: Partial<Quote> = {}): Quote {
  const current = over.current_version ?? version();
  return {
    id: QUOTE_ID,
    number: "P-2026-0015",
    status: "draft",
    customer: { id: CUSTOMER_ID, name: "Ana Gil" },
    created_at: "2026-12-10T10:00:00Z",
    lock_version: 1,
    has_unsent_version: current.state === "draft" && current.version > 1,
    in_force_version: null,
    current_version: current,
    versions: [
      {
        version: current.version,
        state: current.state,
        created_at: current.created_at,
        sent_at: current.sent_at,
        valid_until: current.valid_until,
        base: current.totals.base,
        total: current.totals.total,
      },
    ],
    ...over,
  };
}

/** Un presupuesto enviado y completo (IVA resuelto). */
export function sentQuote(over: Partial<Quote> = {}): Quote {
  const current = version({
    state: "sent",
    sent_at: "2026-12-02T09:00:00Z",
    valid_until: "2027-01-01",
    recipient_type: "private",
    dwelling_over_two_years: true,
    missing_send_data: [],
    totals: totals({
      vat_status: "resolved",
      vat_pending_reason: null,
      works_rate: "10.00",
      breakdown: [{ rate: "10.00", base: "135.00", amount: "13.50" }],
      tax: "13.50",
      total: "148.50",
    }),
  });
  return quote({
    status: "sent",
    in_force_version: 1,
    current_version: current,
    ...over,
  });
}

export function summary(id: string, over: Partial<QuoteSummary> = {}): QuoteSummary {
  return {
    id,
    number: "P-2026-0014",
    status: "sent",
    customer: { id: CUSTOMER_ID, name: "Marta López García" },
    subject: "Cuarto de baño",
    version: 1,
    created_at: "2026-12-01T10:00:00Z",
    sent_at: "2026-12-02T09:00:00Z",
    valid_until: "2027-01-01",
    base: "3500.00",
    total: "4235.00",
    vat_status: "resolved",
    unpriced_lines: 0,
    has_unsent_version: false,
    lock_version: 1,
    ...over,
  };
}

export const counts = {
  draft: 1,
  sent: 2,
  accepted: 0,
  rejected: 0,
  expired: 0,
  partially_invoiced: 0,
  invoiced: 1,
};

export function catalogItem(over: Partial<CatalogItem> = {}): CatalogItem {
  return {
    id: "k1111111-1111-4111-8111-111111111111",
    concept: "Punto de luz",
    unit: "ud",
    reference_price: "45.00",
    is_material: false,
    origin: "manual",
    status: "active",
    archived_at: null,
    created_at: "2026-12-01T10:00:00Z",
    ...over,
  };
}

// --- Router de pruebas ---------------------------------------------------------------------------
import { createMemoryHistory, createRouter, type RouteRecordRaw } from "vue-router";

const stub = { template: "<div />" };

/** Un router en memoria con las rutas de presupuestos y catálogo; `routes` pisa las de la pantalla. */
export function testRouter(routes: RouteRecordRaw[] = []) {
  const names = new Set(routes.map((r) => r.name));
  const base: RouteRecordRaw[] = [
    { path: "/", name: "chat", component: stub },
    { path: "/documentos/:id", name: "document-review", component: stub },
    { path: "/presupuestos", name: "quotes", component: stub },
    { path: "/presupuestos/nuevo", name: "quote-new", component: stub },
    { path: "/presupuestos/:id", name: "quote", component: stub },
    { path: "/presupuestos/:id/pdf", name: "quote-pdf", component: stub },
    { path: "/presupuestos/:id/facturar", name: "quote-billing", component: stub },
    { path: "/presupuestos/:id/versiones/:n", name: "quote-version", component: stub },
    { path: "/catalogo", name: "catalog", component: stub },
    { path: "/mis-datos", name: "profile", component: stub },
  ].filter((r) => !names.has(r.name));
  return createRouter({ history: createMemoryHistory(), routes: [...base, ...routes] });
}
