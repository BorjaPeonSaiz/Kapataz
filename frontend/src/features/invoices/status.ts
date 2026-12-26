// Chips de una factura (docs/08 §3.3): siempre icono y texto, como mucho dos. El de cobro sale del
// saldo que calcula el servidor (ADR-037); aquí solo se elige cuál enseñar.
import { formatMoney } from "@/lib/format";
import type { Balance, InvoiceSummary, ListState } from "./api";

export type ChipTone = "neutral" | "success" | "warning" | "danger" | "draft";
export type ChipIcon =
  "pencil" | "circle" | "half" | "check" | "minus" | "return" | "clock" | "layers";
export type Chip = {
  key: string;
  tone: ChipTone;
  icon: ChipIcon;
  /** Días de retraso, para «Vencida hace N días». */
  days?: number;
  muted?: boolean;
};

export type ChipInput = Pick<InvoiceSummary, "status" | "kind" | "balance" | "substituted_by"> & {
  /** Tiene rectificativas por diferencias: lo da el listado y, en la ficha, su saldo. */
  rectified?: boolean;
};

function paymentChip(balance: Balance): Chip {
  if (balance.days_overdue !== null && Number(balance.overdue) > 0) {
    return { key: "overdue", tone: "danger", icon: "clock", days: balance.days_overdue };
  }
  switch (balance.status) {
    case "pending":
      return { key: "pending", tone: "neutral", icon: "circle" };
    case "partially_paid":
      return { key: "partially_paid", tone: "neutral", icon: "half" };
    case "paid":
      return { key: "paid", tone: "success", icon: "check" };
    case "refund_due":
      return { key: "refund_due", tone: "warning", icon: "return" };
    default:
      return { key: "nothing_due", tone: "neutral", icon: "minus" };
  }
}

export function invoiceChips(invoice: ChipInput): Chip[] {
  if (invoice.status === "draft") return [{ key: "draft", tone: "draft", icon: "pencil" }];
  // La sustituida no lleva chip de cobro: su saldo está en la nueva.
  if (invoice.substituted_by) {
    return [{ key: "substituted", tone: "neutral", icon: "layers", muted: true }];
  }
  const chips: Chip[] = [];
  if (invoice.balance) chips.push(paymentChip(invoice.balance));
  if (invoice.kind === "corrective")
    chips.push({ key: "corrective", tone: "neutral", icon: "layers" });
  else if (invoice.rectified) chips.push({ key: "rectified", tone: "neutral", icon: "layers" });
  return chips;
}

export const FILTER_KEYS = [
  "all",
  "draft",
  "unpaid",
  "overdue",
  "paid",
] as const satisfies readonly ListState[];

export const isListState = (value: unknown): value is ListState =>
  typeof value === "string" && [...FILTER_KEYS, "refund_due"].includes(value);

/** Qué pasará con el dinero al emitir una rectificativa (docs/08 §10.2). */
export function balanceAfterText(
  t: (key: string, values?: Record<string, string>) => string,
  after: Pick<Balance, "status" | "pending" | "refundable">,
): string {
  if (after.status === "refund_due") {
    return t("invoices.issue.afterRefund", { amount: formatMoney(after.refundable) });
  }
  if (after.status === "pending" || after.status === "partially_paid") {
    return t("invoices.issue.afterPending", { amount: formatMoney(after.pending) });
  }
  return t("invoices.issue.afterNothing");
}
