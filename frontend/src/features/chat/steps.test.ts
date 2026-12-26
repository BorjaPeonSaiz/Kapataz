import { describe, expect, it } from "vitest";
import { createAppI18n } from "@/i18n";
import { describeSteps, type Translate } from "./steps";
import { entity, step } from "./testing";

const i18n = createAppI18n();
const t = i18n.global.t as unknown as Translate;
const customer = (name: string | null) =>
  entity({ kind: "customer", number: null, issue_date: null, customer_name: name });
const rowsOf = (s: ReturnType<typeof step>) => describeSteps([s], t)[0]!.rows;
const periodOf = (args: Record<string, string>) =>
  rowsOf(step({ tool: "listar_facturas", arguments: args })).find((r) => r.label === "periodo")
    ?.value;

describe("panel «Cómo lo he calculado»", () => {
  it("CA-CH-29: nombre llano, parámetros con su etiqueta y número de resultados req('RF-CO-07')", () => {
    const [view] = describeSteps(
      [
        step({
          arguments: {
            cliente_id: customer("Reformas López"),
            desde: "2026-01-01",
            hasta: "2026-03-31",
          },
          row_count: 12,
        }),
      ],
      t,
    );
    expect(view!.name).toBe("Total facturado");
    expect(view!.rows).toEqual([
      { label: "cliente", value: "Reformas López" },
      { label: "periodo", value: "1 ene – 31 mar 2026" },
    ]);
    expect(view!.result).toBe("12 resultados");
  });

  it("CA-CH-30: los cinco formatos de periodo req('RF-CO-07')", () => {
    expect(periodOf({ desde: "2026-01-01", hasta: "2026-03-31" })).toBe("1 ene – 31 mar 2026");
    expect(periodOf({ desde: "2025-11-15", hasta: "2026-03-31" })).toBe(
      "15 nov 2025 – 31 mar 2026",
    );
    expect(periodOf({ desde: "2026-01-01" })).toBe("desde el 1 ene 2026");
    expect(periodOf({ hasta: "2026-03-31" })).toBe("hasta el 31 mar 2026");
    expect(periodOf({})).toBe("todo el histórico");
  });

  it("CA-CH-31: el cliente sale por su nombre; sin nombre, «un cliente»; nunca su referencia req('RF-CO-07')", () => {
    const named = rowsOf(step({ arguments: { cliente_id: customer("Ana Gil") } }));
    expect(named[0]).toEqual({ label: "cliente", value: "Ana Gil" });
    const unnamed = rowsOf(step({ arguments: { cliente_id: customer(null) } }));
    expect(unnamed[0]).toEqual({ label: "cliente", value: "un cliente" });
    // Un valor que no es una entidad (p. ej. «c1») no se enseña.
    const raw = rowsOf(step({ arguments: { cliente_id: "c1" } }));
    expect(JSON.stringify(raw)).not.toContain("c1");
  });

  it("sin cliente, total facturado y pendiente de cobro dicen «todos los clientes» req('RF-CO-07')", () => {
    expect(rowsOf(step({ tool: "total_facturado" }))[0]).toEqual({
      label: "cliente",
      value: "todos los clientes",
    });
    expect(rowsOf(step({ tool: "pendientes_de_cobro" }))[0]?.value).toBe("todos los clientes");
    expect(rowsOf(step({ tool: "listar_facturas" })).some((r) => r.label === "cliente")).toBe(
      false,
    );
  });

  it("CA-CH-31b: las compras dicen su proveedor por su nombre, o todos, y su agrupación req('RF-CM-03')", () => {
    const supplier = entity({ kind: "supplier", customer_name: null, supplier_name: "Pérez" });
    const args = { proveedor_id: supplier, desde: "2026-01-01", hasta: "2026-03-31" };
    const [view] = describeSteps([step({ tool: "total_comprado", arguments: args })], t);
    expect(view!.name).toBe("Total comprado");
    expect(view!.rows).toEqual([
      { label: "proveedor", value: "Pérez" },
      { label: "periodo", value: "1 ene – 31 mar 2026" },
    ]);
    const unnamed = { ...supplier, supplier_name: null };
    expect(
      rowsOf(step({ tool: "precio_de_coste", arguments: { proveedor_id: unnamed } }))[0]?.value,
    ).toBe("un proveedor");
    expect(
      rowsOf(step({ tool: "total_comprado", arguments: { agrupar_por: "proveedor" } })),
    ).toEqual([
      { label: "proveedor", value: "todos los proveedores" },
      { label: "agrupado por", value: "proveedor" },
    ]);
    expect(rowsOf(step({ tool: "precio_de_coste", arguments: { concepto: "cable" } }))).toEqual([
      { label: "proveedor", value: "todos los proveedores" },
      { label: "trabajo o material", value: "«cable»" },
    ]);
  });

  it("los demás parámetros usan las etiquetas y valores llanos del diseño req('RF-CO-07')", () => {
    expect(
      rowsOf(
        step({
          tool: "listar_facturas",
          arguments: { origen: "historico", limite: 20, agrupar_por: "anio" },
        }),
      ),
    ).toEqual([
      { label: "periodo", value: "todo el histórico" },
      { label: "agrupado por", value: "año" },
      { label: "cuántos", value: "hasta 20" },
      { label: "de dónde", value: "importadas de tu histórico" },
    ]);
    expect(rowsOf(step({ tool: "ranking_clientes", arguments: { limite: 5 } }))).toContainEqual({
      label: "cuántos",
      value: "los 5 primeros",
    });
    expect(
      rowsOf(
        step({ tool: "listar_presupuestos", arguments: { estado: "pendientes_de_respuesta" } }),
      ),
    ).toContainEqual({ label: "estado", value: "pendientes de respuesta" });
    expect(
      rowsOf(step({ tool: "pendientes_de_cobro", arguments: { solo_vencidas: true } })),
    ).toContainEqual({ label: "solo", value: "las vencidas" });
    expect(
      rowsOf(step({ tool: "pendientes_de_cobro", arguments: { solo_vencidas: false } })).some(
        (r) => r.label === "solo",
      ),
    ).toBe(false);
  });

  it("CA-CH-32: los textos de búsqueda van entre comillas angulares y tal cual req('RF-CO-07')", () => {
    expect(rowsOf(step({ tool: "buscar_clientes", arguments: { texto: "Reformas Lóp" } }))).toEqual(
      [{ label: "nombre buscado", value: "«Reformas Lóp»" }],
    );
    expect(
      rowsOf(step({ tool: "precio_habitual", arguments: { concepto: "<b>azulejo</b>" } })),
    ).toEqual([{ label: "trabajo o material", value: "«<b>azulejo</b>»" }]);
    expect(
      rowsOf(step({ tool: "buscar_trabajos_similares", arguments: { descripcion: "baño" } })),
    ).toEqual([{ label: "trabajo buscado", value: "«baño»" }]);
  });

  it("un parámetro desconocido se omite sin enseñar su nombre técnico req('RF-CO-07')", () => {
    const rows = rowsOf(step({ tool: "buscar_clientes", arguments: { campo_raro: "x" } }));
    expect(rows).toEqual([]);
  });

  it("resultados: ninguno, uno y varios; una consulta fallida lo dice req('RF-CO-07')", () => {
    const result = (s: ReturnType<typeof step>) => describeSteps([s], t)[0]!.result;
    expect(result(step({ row_count: 0 }))).toBe("Sin resultados");
    expect(result(step({ row_count: 1 }))).toBe("1 resultado");
    expect(result(step({ row_count: 7 }))).toBe("7 resultados");
    expect(result(step({ row_count: null, failed: true }))).toBe("No se ha podido consultar.");
  });

  it("el mismo paso con los mismos parámetros sale una vez; con otros, otra vez req('RF-CO-07')", () => {
    const a = step({ arguments: { desde: "2026-01-01", hasta: "2026-03-31" } });
    const b = step({ arguments: { desde: "2026-04-01", hasta: "2026-06-30" } });
    expect(describeSteps([a, { ...a }, b], t)).toHaveLength(2);
  });

  it("una herramienta desconocida se llama «Consulta» y las de propuesta no tienen paso req('RF-CO-07')", () => {
    const views = describeSteps(
      [step({ tool: "algo_nuevo" }), step({ tool: "proponer_factura" })],
      t,
    );
    expect(views.map((v) => v.name)).toEqual(["Consulta"]);
    // `key` solo identifica el paso en la lista; lo que se pinta no lleva el nombre técnico.
    const visible = views.flatMap((v) => [v.name, v.result, ...v.rows.map((r) => r.value)]);
    expect(visible.join(" ")).not.toContain("algo_nuevo");
  });
});
