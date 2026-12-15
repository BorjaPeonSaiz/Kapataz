// Texto del origen de un precio (RN-06, RN-07; docs/07 §5.5). Se compone en la SPA a partir de
// los datos del servidor: nunca se pinta texto libre que venga de la API.
import { formatMoney, formatNumber } from "@/lib/format";
import type { PriceSource, ReplacedProposal } from "./api";

// RN-07: con menos de 3 muestras no se propone la mediana.
const MIN_SAMPLES = 3;

type T = (key: string, named?: Record<string, unknown>, plural?: number) => string;

/** Una línea sin precio (RN-06): se avisa y no se puede enviar. */
export function isUnpriced(source: PriceSource): boolean {
  return source.kind === "none";
}

export function originText(t: T, source: PriceSource): string {
  switch (source.kind) {
    case "catalog":
      return t("quotes.origin.catalog");
    case "manual":
      return t("quotes.origin.manual");
    case "similar_quote":
      return source.reference_number
        ? t("quotes.origin.similar", { number: source.reference_number })
        : t("quotes.origin.similarNoNumber");
    case "history_median": {
      const count = source.sample_count ?? 0;
      return t(
        "quotes.origin.median",
        { count, min: formatNumber(source.min), max: formatNumber(source.max) },
        count,
      );
    }
    case "none": {
      // La línea no guarda sus muestras: la pantalla las pregunta (`useSampleCounts`). Sin ese
      // dato, o con muestras suficientes (la persona borró el precio), solo «Sin precio».
      const count = source.sample_count;
      if (count === 0) return t("quotes.origin.noneZero");
      if (count === null || count >= MIN_SAMPLES) return t("quotes.origin.noneBare");
      return t("quotes.origin.noneFew", { count }, count);
    }
  }
}

/** Frase de las muestras descartadas por salirse de lo normal (solo en la mediana). */
export function excludedText(t: T, source: PriceSource): string {
  const k = source.kind === "history_median" ? (source.excluded_count ?? 0) : 0;
  return k > 0 ? t("quotes.origin.excluded", { count: k }, k) : "";
}

/** «Cambiado por ti. Antes: Mediana de 12 facturas, rango 38,00–52,00 €, 45,00 €» */
export function changedText(t: T, replaced: ReplacedProposal): string {
  const previous = `${originText(t, replaced.price_source)}, ${formatMoney(replaced.unit_price)}`;
  return t("quotes.origin.changed", { previous });
}
