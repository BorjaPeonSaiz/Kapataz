/** Los totales que calcula el servidor, tal como los comparten el presupuesto y la factura. */
export type TotalsFigures = {
  base: string;
  /** `null` con el IVA pendiente. */
  total: string | null;
  vat_status: "pending" | "resolved";
  vat_pending_reason: string | null;
  works_rate: string | null;
  rate_reasons: string[];
  /** Sin tipo (`null`), la inversión del sujeto pasivo. */
  breakdown: { rate: string | null; base: string; amount: string }[];
};

/** Qué dato decide el IVA pendiente. */
export type VatField = "recipient_type" | "dwelling_over_two_years";
