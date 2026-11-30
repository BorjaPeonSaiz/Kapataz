import type { FieldLocation } from "./api";

/** Caja de un campo dudoso sobre el PDF. */
export interface PdfMark {
  /** Ruta del campo (`customer.tax_id`, `lines[2].amount`). */
  key: string;
  /** Número que une la marca con el aviso y con la insignia del campo. */
  n: number;
  location: FieldLocation;
  /** Campo enfocado o elegido: trazo sólido y más grueso. */
  active: boolean;
}
