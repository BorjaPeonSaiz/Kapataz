// Datos de prueba de facturas y «Mis datos» (solo los usan las pruebas).
import type { RouteRecordRaw } from "vue-router";
import type { Professional } from "@/features/profile/api";
import { testRouter as quotesRouter } from "@/features/quotes/testing";
import type {
  Balance,
  CorrectionOptions,
  Invoice,
  InvoiceLine,
  InvoiceSummary,
  InvoiceTotals,
  IssueSummary,
  QuoteBilling,
} from "./api";

export const INVOICE_ID = "f1111111-1111-4111-8111-111111111111";
export const OTHER_ID = "f2222222-2222-4222-8222-222222222222";
export const CUSTOMER_ID = "c1111111-1111-4111-8111-111111111111";
export const QUOTE_ID = "q1111111-1111-4111-8111-111111111111";
export const QUOTE_LINE_ID = "l1111111-1111-4111-8111-111111111111";
export const QUOTE_LINE_2 = "l2222222-2222-4222-8222-222222222222";

export function invoiceLine(over: Partial<InvoiceLine> = {}): InvoiceLine {
  return {
    position: 1,
    description: "Punto de luz",
    quantity: "3.0000",
    unit: "ud",
    unit_price: "45.00",
    discount_pct: null,
    is_material: false,
    outside_works: false,
    amount: "135.00",
    origin: null,
    quote_line_id: null,
    prior_invoice_id: null,
    ...over,
  };
}

export function invoiceTotals(over: Partial<InvoiceTotals> = {}): InvoiceTotals {
  return {
    base: "135.00",
    vat_status: "resolved",
    vat_pending_reason: null,
    works_rate: "21",
    rate_reasons: [],
    breakdown: [{ rate: "21", base: "135.00", amount: "28.35" }],
    tax: "28.35",
    total: "163.35",
    withholding: "0.00",
    guarantee: "0.00",
    amount_due: "163.35",
    ...over,
  };
}

export function balance(over: Partial<Balance> = {}): Balance {
  return {
    status: "pending",
    collectible: "163.35",
    paid: "0.00",
    pending: "163.35",
    refundable: "0.00",
    due_now: "163.35",
    overdue: "0.00",
    days_overdue: null,
    next_due: "2027-01-16",
    ...over,
  };
}

export function invoice(over: Partial<Invoice> = {}): Invoice {
  return {
    id: INVOICE_ID,
    kind: "invoice",
    status: "draft",
    phase: null,
    number: null,
    issue_date: null,
    issued_at: null,
    customer: { id: CUSTOMER_ID, name: "Comunidad Calle Mayor 3" },
    quote: null,
    description: "Instalación eléctrica",
    gross_amount: null,
    lines: [invoiceLine()],
    recipient_type: "business",
    dwelling_over_two_years: null,
    reverse_charge: false,
    withholding_pct: null,
    last_withholding_pct: null,
    guarantee: null,
    operation_date: null,
    due_date: null,
    issuer: null,
    recipient: null,
    totals: invoiceTotals(),
    warnings: [],
    pending_excess: null,
    final: null,
    correction: null,
    settlement: null,
    missing: [],
    created_at: "2026-12-17T09:00:00Z",
    lock_version: 1,
    ...over,
  };
}

export function issuedInvoice(over: Partial<Invoice> = {}): Invoice {
  return invoice({
    status: "issued",
    number: "F-2026-0007",
    issue_date: "2026-12-17",
    issued_at: "2026-12-17T10:00:00Z",
    due_date: "2027-01-16",
    settlement: {
      balance: balance(),
      movements: [],
      shared_with: [],
      substituted_by: null,
      warn_methods: [],
    },
    ...over,
  });
}

export function summary(over: Partial<InvoiceSummary> = {}): InvoiceSummary {
  return {
    id: INVOICE_ID,
    kind: "invoice",
    status: "issued",
    phase: null,
    number: "F-2026-0007",
    customer: { id: CUSTOMER_ID, name: "Comunidad Calle Mayor 3" },
    description: "Instalación eléctrica",
    issue_date: "2026-12-17",
    due_date: "2027-01-16",
    total: "163.35",
    balance: balance(),
    balance_with: null,
    substituted_by: null,
    rectified: false,
    ...over,
  };
}

export function issueSummary(over: Partial<IssueSummary> = {}): IssueSummary {
  return {
    lock_version: 1,
    number: "F-2026-0007",
    issue_date: "2026-12-17",
    due_date: "2027-01-16",
    customer_name: "Comunidad Calle Mayor 3",
    description: "Instalación eléctrica",
    issuer: { name: "Electricidad Pérez", tax_id: "12345678Z", address: "C/ Uno 1" },
    recipient: { name: "Comunidad Calle Mayor 3", tax_id: "H12345678", address: "C/ Mayor 3" },
    totals: invoiceTotals(),
    warnings: [],
    pending_excess: null,
    extra_vat: "0.00",
    missing: [],
    series_clash: null,
    demo: true,
    balance_after: null,
    ...over,
  };
}

export function professional(over: Partial<Professional> = {}): Professional {
  return {
    name: "Electricidad Pérez",
    trade_name: null,
    tax_id: "12345678Z",
    address: "C/ Uno 1, Madrid",
    phone: null,
    email: null,
    iban: null,
    payment_days: 30,
    invoice_series: "F",
    lock_version: 1,
    tax_id_locked: false,
    series_locked: false,
    next_number: "F-2026-0001",
    series_clash: null,
    ...over,
  };
}

const stub = { template: "<div />" };

/** El enrutador de presupuestos con las rutas de facturas y «Mis datos». */
export function testRouter(routes: RouteRecordRaw[] = []) {
  const names = new Set(routes.map((r) => r.name));
  const base: RouteRecordRaw[] = [
    { path: "/facturas", name: "invoices", component: stub },
    { path: "/facturas/nueva", name: "invoice-new", component: stub },
    { path: "/facturas/:id", name: "invoice", component: stub },
    { path: "/facturas/:id/pdf", name: "invoice-pdf", component: stub },
    { path: "/facturas/:id/corregir", name: "invoice-correct", component: stub },
    { path: "/mis-datos", name: "profile", component: stub },
  ].filter((r) => !names.has(r.name));
  return quotesRouter([...base, ...routes]);
}

/** Lo facturado de un presupuesto aceptado, sin facturas todavía. */
export function quoteBilling(over: Partial<QuoteBilling> = {}): QuoteBilling {
  return {
    quote_id: QUOTE_ID,
    number: "P-2026-0015",
    status: "accepted",
    quoted: "1000.00",
    invoiced: "0.00",
    pending: "1000.00",
    difference: "-1000.00",
    works_rate: "10",
    extra_vat: "0.00",
    invoices: [],
    phases: [
      { phase: "full", available: true, reason: null, separate_outside: false },
      { phase: "advance", available: true, reason: null, separate_outside: false },
      { phase: "progress", available: true, reason: null, separate_outside: false },
      { phase: "final", available: false, reason: "no_prior_phases", separate_outside: false },
    ],
    lines: [
      {
        quote_line_id: QUOTE_LINE_ID,
        description: "Alicatado de paredes",
        unit: "m²",
        unit_price: "32.00",
        quantity: "24.000",
        certified: "10.000",
        remaining: "14.000",
      },
      {
        quote_line_id: QUOTE_LINE_2,
        description: "Plato de ducha",
        unit: "ud",
        unit_price: "232.00",
        quantity: "1.000",
        certified: "0.000",
        remaining: "1.000",
      },
    ],
    ...over,
  };
}

/** Qué se puede corregir de la factura emitida de prueba. */
export function correctionOptions(over: Partial<CorrectionOptions> = {}): CorrectionOptions {
  const cause = (
    c: CorrectionOptions["causes"][number]["cause"],
    invoice_class: "R1" | "R4",
    correction_type: "substitution" | "difference",
  ) => ({ cause: c, available: true, reason: null, correction_type, invoice_class });
  return {
    draft_id: null,
    causes: [
      cause("wrong_data", "R4", "substitution"),
      cause("wrong_amount", "R4", "difference"),
      cause("work_changed", "R1", "difference"),
      cause("wrong_vat", "R1", "substitution"),
      cause("not_due", "R4", "difference"),
    ],
    lines: [
      {
        position: 1,
        description: "Punto de luz",
        quantity: "3.0000",
        unit: "ud",
        unit_price: "45.00",
        discount_pct: null,
        is_material: false,
        outside_works: false,
        invoiced: "135.00",
      },
    ],
    gross_amount: null,
    ...over,
  };
}
