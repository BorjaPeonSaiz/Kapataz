// Filtros de las compras (docs/10 §8), que viven en la URL como los de presupuestos y facturas:
// sobreviven a recargar y vuelven con el botón atrás. El nombre del proveedor no va en ella.
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { quarterOf, quarterRange, spainToday } from "@/lib/spainDate";
import type { PurchaseFilter, PurchaseKind } from "./api";

export const PERIODS = ["month", "quarter", "year", "last_year", "all", "range"] as const;
export type Period = (typeof PERIODS)[number];
export const KINDS: PurchaseKind[] = ["invoice", "delivery_note", "offer"];
export type KindFilter = PurchaseKind | "all";

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** Los días de un periodo, los dos incluidos; `null` si es todo o son fechas a mano. */
export function periodRange(period: Period, today = spainToday()) {
  const year = Number(today.slice(0, 4));
  switch (period) {
    case "month": {
      const last = new Date(Date.UTC(year, Number(today.slice(5, 7)), 0)).getUTCDate();
      return { start: `${today.slice(0, 7)}-01`, end: `${today.slice(0, 7)}-${last}` };
    }
    case "quarter":
      return quarterRange(quarterOf(today));
    case "year":
      return { start: `${year}-01-01`, end: `${year}-12-31` };
    case "last_year":
      return { start: `${year - 1}-01-01`, end: `${year - 1}-12-31` };
    default:
      return null;
  }
}

export function usePurchaseQuery() {
  const route = useRoute();
  const router = useRouter();
  const text = (key: string) => {
    const value = route.query[key];
    return typeof value === "string" ? value : "";
  };

  const period = computed<Period>(() => {
    const value = text("periodo") as Period;
    return PERIODS.includes(value) ? value : "quarter";
  });
  const kind = computed<KindFilter>(() => {
    const value = text("clase") as PurchaseKind;
    return KINDS.includes(value) ? value : "all";
  });
  const supplierId = computed(() => (UUID.test(text("proveedor")) ? text("proveedor") : ""));
  const start = computed(() => (DAY.test(text("desde")) ? text("desde") : ""));
  const end = computed(() => (DAY.test(text("hasta")) ? text("hasta") : ""));

  /** Lo que se pide al servidor; `null` si a las fechas a mano les falta una o están al revés. */
  const filter = computed<PurchaseFilter | null>(() => {
    const range =
      period.value === "range" ? { start: start.value, end: end.value } : periodRange(period.value);
    if (range && (!range.start || !range.end || range.start > range.end)) return null;
    return {
      ...(supplierId.value ? { supplier_id: supplierId.value } : {}),
      ...(kind.value !== "all" ? { kind: kind.value } : {}),
      ...(range ? { from: range.start, to: range.end } : {}),
    };
  });

  function go(changes: Record<string, string | undefined>) {
    const query = { ...route.query, ...changes };
    void router.replace({
      query: Object.fromEntries(Object.entries(query).filter(([, value]) => value)),
    });
  }
  function setPeriod(next: Period) {
    // Las fechas a mano parten de las del periodo que se estaba viendo.
    const range = next === "range" ? (periodRange(period.value) ?? periodRange("quarter")) : null;
    go({
      periodo: next === "quarter" ? undefined : next,
      desde: range?.start,
      hasta: range?.end,
    });
  }

  return {
    period,
    kind,
    supplierId,
    start,
    end,
    filter,
    setPeriod,
    setKind: (next: KindFilter) => go({ clase: next === "all" ? undefined : next }),
    setSupplier: (id: string) => go({ proveedor: id || undefined }),
    setStart: (day: string) => go({ desde: day || undefined }),
    setEnd: (day: string) => go({ hasta: day || undefined }),
    /** Sin ningún filtro y en todas las fechas. */
    showAll: () =>
      go({
        proveedor: undefined,
        clase: undefined,
        periodo: "all",
        desde: undefined,
        hasta: undefined,
      }),
  };
}
