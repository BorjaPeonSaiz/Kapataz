// Catálogo de herramientas del asistente (ADR-018): nombre técnico → claves de i18n.
// La SPA nunca muestra el nombre técnico; si llega uno que no conoce, usa el texto de reserva.
const TOOL_KEYS: Record<string, string> = {
  buscar_clientes: "searchCustomers",
  total_facturado: "totalInvoiced",
  ranking_clientes: "customerRanking",
  precio_habitual: "usualPrice",
  listar_facturas: "listInvoices",
  listar_presupuestos: "listQuotes",
  pendientes_de_cobro: "outstandingPayments",
  buscar_trabajos_similares: "searchSimilarWork",
  buscar_proveedores: "searchSuppliers",
  total_comprado: "totalPurchased",
  precio_de_coste: "costPrice",
};

/** Las herramientas de propuesta (Bloque 7) no tienen paso en el panel de cálculo. */
export function isProposalTool(tool: string): boolean {
  return tool.startsWith("proponer_");
}

/** Clave de i18n del texto en vivo («Consultando tus facturas…»). */
export function toolActivityKey(tool: string): string {
  if (isProposalTool(tool)) return "chat.tool.propose";
  const key = TOOL_KEYS[tool];
  return key ? `chat.tool.${key}` : "chat.tool.unknown";
}

/** Clave de i18n del nombre llano en el panel («Total facturado»). */
export function toolStepKey(tool: string): string {
  const key = TOOL_KEYS[tool];
  return key ? `chat.calc.step.${key}` : "chat.calc.step.unknown";
}
