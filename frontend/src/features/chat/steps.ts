// «Cómo lo he calculado» (RF-CO-07): convierte los eventos `step` en filas legibles.
// Solo presenta lo que el servidor ya resolvió (fechas ISO, códigos, el cliente o el proveedor por su nombre);
// no calcula nada ni muestra nombres técnicos de herramienta o de parámetro.
import { formatDateMedium, formatDateRange } from "@/lib/format";
import type { ChatEntity, ChatStep } from "./sse";
import { isProposalTool, toolStepKey } from "./tools";

export type Translate = (key: string, named?: Record<string, unknown>, plural?: number) => string;

export interface StepRow {
  label: string;
  value: string;
}

export interface StepView {
  key: string;
  name: string;
  rows: StepRow[];
  result: string;
}

const TOOLS_WITH_ALL_CUSTOMERS = new Set(["total_facturado", "pendientes_de_cobro"]);
const TOOLS_WITH_ALL_SUPPLIERS = new Set(["total_comprado", "precio_de_coste"]);
const TOOLS_WITH_PERIOD = new Set([
  "total_facturado",
  "ranking_clientes",
  "listar_facturas",
  "listar_presupuestos",
]);

const GROUP_BY: Record<string, string> = {
  mes: "month",
  trimestre: "quarter",
  anio: "year",
  cliente: "customer",
  proveedor: "supplier",
};
const ORIGIN: Record<string, string> = { emitidas: "issued", historico: "historical" };
const STATUS: Record<string, string> = {
  pendientes_de_respuesta: "pending",
  aceptados: "accepted",
  rechazados: "rejected",
  borradores: "drafts",
};

const isEntity = (v: unknown): v is ChatEntity => typeof v === "object" && v !== null;

function sameStep(step: ChatStep): string {
  const entries = Object.entries(step.arguments)
    .map(([k, v]) => [k, isEntity(v) ? v.id : v] as const)
    .sort(([a], [b]) => (a < b ? -1 : 1));
  return JSON.stringify([step.tool, entries]);
}

function rowsOf(step: ChatStep, t: Translate): StepRow[] {
  const args = step.arguments;
  const rows: StepRow[] = [];
  const p = (key: string, named?: Record<string, unknown>) => t(`chat.calc.param.${key}`, named);
  const v = (key: string) => t(`chat.calc.value.${key}`);
  const text = (arg: unknown) => (typeof arg === "string" ? p("quoted", { text: arg }) : "");

  // cliente
  const customer = args.cliente_id;
  if (customer !== undefined) {
    const name = isEntity(customer) ? customer.customer_name : null;
    rows.push({ label: p("customer"), value: name || p("customerUnknown") });
  } else if (TOOLS_WITH_ALL_CUSTOMERS.has(step.tool)) {
    rows.push({ label: p("customer"), value: p("customerAll") });
  }

  // proveedor
  const supplier = args.proveedor_id;
  if (supplier !== undefined) {
    const name = isEntity(supplier) ? supplier.supplier_name : null;
    rows.push({ label: p("supplier"), value: name || p("supplierUnknown") });
  } else if (TOOLS_WITH_ALL_SUPPLIERS.has(step.tool)) {
    rows.push({ label: p("supplier"), value: p("supplierAll") });
  }

  // periodo
  const from = typeof args.desde === "string" ? args.desde : "";
  const to = typeof args.hasta === "string" ? args.hasta : "";
  if (from && to) {
    rows.push({ label: p("period"), value: formatDateRange(from, to) });
  } else if (from) {
    rows.push({ label: p("period"), value: p("periodFrom", { date: formatDateMedium(from) }) });
  } else if (to) {
    rows.push({ label: p("period"), value: p("periodTo", { date: formatDateMedium(to) }) });
  } else if (TOOLS_WITH_PERIOD.has(step.tool)) {
    rows.push({ label: p("period"), value: p("periodAll") });
  }

  const groupBy = typeof args.agrupar_por === "string" ? GROUP_BY[args.agrupar_por] : undefined;
  if (groupBy) rows.push({ label: p("groupBy"), value: v(groupBy) });

  if (typeof args.limite === "number") {
    const key = step.tool === "ranking_clientes" ? "limitTop" : "limitUpTo";
    rows.push({ label: p("limit"), value: p(key, { n: args.limite }) });
  }

  const origin = typeof args.origen === "string" ? ORIGIN[args.origen] : undefined;
  if (origin) {
    rows.push({ label: p("origin"), value: v(origin) });
  } else if (step.tool === "listar_facturas") {
    rows.push({ label: p("origin"), value: p("originAll") });
  }

  const status = typeof args.estado === "string" ? STATUS[args.estado] : undefined;
  if (status) rows.push({ label: p("status"), value: v(status) });

  if (args.solo_vencidas === true) rows.push({ label: p("only"), value: p("onlyOverdue") });

  if (typeof args.texto === "string") {
    rows.push({ label: p("searchedName"), value: text(args.texto) });
  }
  if (typeof args.concepto === "string") {
    rows.push({ label: p("searchedConcept"), value: text(args.concepto) });
  }
  if (typeof args.descripcion === "string") {
    rows.push({ label: p("searchedWork"), value: text(args.descripcion) });
  }
  return rows;
}

/** Pasos del panel, en el orden de uso y sin repetir el mismo paso con los mismos parámetros. */
export function describeSteps(steps: readonly ChatStep[], t: Translate): StepView[] {
  const seen = new Set<string>();
  const views: StepView[] = [];
  for (const step of steps) {
    if (isProposalTool(step.tool)) continue;
    const key = sameStep(step);
    if (seen.has(key)) continue;
    seen.add(key);
    const count = step.row_count ?? 0;
    const result = step.failed ? t("chat.calc.failed") : t("chat.calc.results", { count }, count);
    views.push({ key, name: t(toolStepKey(step.tool)), rows: rowsOf(step, t), result });
  }
  return views;
}
