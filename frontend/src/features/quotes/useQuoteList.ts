// Listado de presupuestos (docs/07 §4), con los recuentos por filtro que calcula el servidor.
import { computed } from "vue";
import { useCursorList } from "@/components/list/useCursorList";
import { listQuotes, type QuoteCounts, type QuoteSummary } from "./api";
import { FILTER_STATUSES, type FilterKey } from "./status";

export function useQuoteList() {
  const list = useCursorList<QuoteSummary, QuoteCounts, { filter: FilterKey; q: string }>(
    ({ filter, q }, cursor) => listQuotes({ status: FILTER_STATUSES[filter], q, cursor }),
  );

  /** Cuántos presupuestos hay con cada filtro (con la búsqueda y sin el filtro de estado). */
  const filterCounts = computed<Record<FilterKey, number> | null>(() => {
    const c = list.counts.value;
    if (!c) return null;
    const invoiced = c.partially_invoiced + c.invoiced;
    return {
      all: c.draft + c.sent + c.accepted + c.rejected + c.expired + invoiced,
      draft: c.draft,
      sent: c.sent,
      accepted: c.accepted,
      rejected: c.rejected,
      expired: c.expired,
      invoiced,
    };
  });

  return { ...list, filterCounts };
}
