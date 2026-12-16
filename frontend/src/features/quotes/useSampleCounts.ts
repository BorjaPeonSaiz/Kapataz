// Cuántas muestras del histórico hay para las líneas guardadas sin precio (RN-07, docs/07 §5.5):
// «Sin precio: 2 muestras, faltan para proponerlo». La línea no guarda ese dato, así que se
// pregunta al servidor una vez por concepto y unidad. Si la consulta falla, la línea dice solo
// «Sin precio»: es un dato de ayuda y no interrumpe la edición.
import { computed, reactive, watch } from "vue";
import { useQuotesStore } from "@/stores/quotes";
import { getPriceProposal } from "./api";
import { isBlank } from "@/lib/decimal";
import { proposalMark, type DraftForm, type LineForm } from "./draftForm";

export function useSampleCounts(form: DraftForm) {
  const quotes = useQuotesStore();
  const counts = reactive(new Map<string, number>());
  const asked = new Set<string>();

  // `proposedFor` es el concepto ya terminado: a medio escribir no se pregunta.
  const waiting = computed(() =>
    form.lines.filter(
      (l) =>
        l.id !== null &&
        l.priceSource.kind === "none" &&
        isBlank(l.unitPrice) &&
        !isBlank(l.description) &&
        !l.useProposal &&
        l.proposedFor === proposalMark(l),
    ),
  );

  async function ask(line: LineForm) {
    const mark = proposalMark(line);
    if (asked.has(mark)) return;
    asked.add(mark);
    const r = quotes.observe(await getPriceProposal(line.description.trim(), line.unit || null));
    if (r.ok) counts.set(mark, r.data.usual?.sample_count ?? 0);
    else asked.delete(mark);
  }

  watch(
    () => waiting.value.map(proposalMark).join("\n"),
    () => waiting.value.forEach((l) => void ask(l)),
    { immediate: true },
  );

  return (line: LineForm): number | undefined => counts.get(proposalMark(line));
}
