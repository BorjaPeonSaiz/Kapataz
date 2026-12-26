import type { DocumentKind, DocumentSummary } from "./api";

/** Lo que es tuyo y lo que es de un proveedor (RN-14), en el orden en que se ofrece. */
export const OWN_KINDS: DocumentKind[] = ["factura", "presupuesto"];
export const SUPPLIER_KINDS: DocumentKind[] = [
  "factura_proveedor",
  "albaran_proveedor",
  "oferta_proveedor",
];

export const isSupplierKind = (kind: DocumentSummary["kind"] | undefined) =>
  (SUPPLIER_KINDS as unknown[]).includes(kind);

/** Lo elegido en el selector: una clase, «Otro» (no se importa) o nada todavía. */
export type KindChoice = DocumentKind | "otro" | "";
