// Textos de compras (docs/10 §8). Aquí son «documentos de proveedores» y «compras»: nunca
// «gastos», que en contabilidad son otra cosa.
export default {
  title: "Compras",
  readOnly:
    "Tu suscripción ha terminado. Puedes ver tus compras, pero no añadir ni corregir ninguna.",
  results: "Compras",
  loading: "Cargando compras",
  more: "Ver más",
  retry: "Volver a intentarlo",
  error: {
    title: "No se han podido cargar las compras",
    body: "No se ha perdido nada. Inténtalo de nuevo.",
  },
  offline: "Sin conexión. Las compras se cargarán cuando vuelva.",
  noAmount: "Sin importe",
  creditNote: "Abono",
  supplier: {
    label: "Proveedor",
    all: "Todos los proveedores",
    chosen: "El proveedor elegido",
    results: "{count} proveedor | {count} proveedores",
  },
  period: {
    label: "Periodo",
    month: "Este mes",
    quarter: "Este trimestre",
    year: "Este año",
    last_year: "El año pasado",
    all: "Todas las fechas",
    range: "Entre dos fechas",
    start: "Desde",
    end: "Hasta",
    invalid: "Pon las dos fechas, la primera antes que la segunda.",
  },
  filter: {
    label: "Filtrar por clase",
    all: "Todas",
    invoice: "Facturas",
    delivery_note: "Albaranes",
    offer: "Presupuestos y tarifas",
  },
  kind: {
    invoice: "Factura",
    delivery_note: "Albarán",
    offer: "Presupuesto o tarifa",
  },
  totals: {
    title: "Facturas del periodo",
    count: "{count} factura | {count} facturas",
    base: "Base",
    tax: "IVA",
    total: "Total",
    note: "Solo cuentan las facturas: los albaranes y las ofertas no suman.",
  },
  empty: {
    title: "Todavía no tienes compras",
    body: "Haz una foto a una factura de un proveedor o sube su PDF desde Documentos.",
    action: "Ir a Documentos",
    filter: "No hay compras con estos filtros.",
    showAll: "Ver todas",
  },
} as const;
