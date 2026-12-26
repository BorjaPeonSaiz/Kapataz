import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { computed, ref } from "vue";
import type { DocumentKind } from "./api";
import { REVIEW_CONTEXT, type FieldInfo } from "./context";
import ExtractionFields from "./ExtractionFields.vue";
import { emptyLine, fromValues, type ExtractionForm } from "./form";

function mountFields(opts: {
  kind?: DocumentKind;
  readonly?: boolean;
  form?: ExtractionForm;
  infos?: Record<string, FieldInfo>;
  errors?: Record<string, string>;
}) {
  const form = opts.form ?? fromValues({ lines: [{ concept: "Pintura", amount: "100.00" }] });
  const w = mount(ExtractionFields, {
    props: { modelValue: form, kind: opts.kind ?? "factura", readonly: opts.readonly ?? false },
    global: {
      provide: {
        [REVIEW_CONTEXT as symbol]: {
          infos: computed(() => opts.infos ?? {}),
          errors: ref(opts.errors ?? {}),
          readonly: computed(() => opts.readonly ?? false),
          showInPdf: () => undefined,
          focused: () => undefined,
        },
      },
    },
  });
  return { w, form };
}

describe("ExtractionFields", () => {
  it("una factura pide vencimiento y un presupuesto, validez req('RF-IN-06')", () => {
    const factura = mountFields({ kind: "factura" }).w;
    const presupuesto = mountFields({ kind: "presupuesto" }).w;

    expect(factura.find('[data-field="due_date"]').exists()).toBe(true);
    expect(factura.find('[data-field="valid_until"]').exists()).toBe(false);
    expect(presupuesto.find('[data-field="valid_until"]').exists()).toBe(true);
    expect(presupuesto.find('[data-field="due_date"]').exists()).toBe(false);
  });

  it("un documento de proveedor pide solo la fecha que lleva req('RF-IN-06')", () => {
    const dates = (kind: DocumentKind) => {
      const { w } = mountFields({ kind });
      return ["due_date", "valid_until"].filter((f) => w.find(`[data-field="${f}"]`).exists());
    };
    expect(dates("factura_proveedor")).toEqual(["due_date"]);
    expect(dates("albaran_proveedor")).toEqual([]);
    expect(dates("oferta_proveedor")).toEqual(["valid_until"]);
  });

  it("añadir y quitar líneas edita el formulario y avisa de lo quitado req('RF-IN-06')", async () => {
    const { w, form } = mountFields({});
    expect(form.lines).toHaveLength(1);

    const add = w.findAll("button").find((b) => b.text() === "Añadir línea")!;
    await add.trigger("click");
    expect(form.lines).toHaveLength(2);
    expect(form.lines[1]).toEqual(emptyLine());

    const remove = w.findAll("button").find((b) => b.text() === "Quitar la línea 1")!;
    await remove.trigger("click");
    expect(form.lines).toHaveLength(1);
    expect(w.emitted("removed")).toHaveLength(1);
  });

  it("en solo lectura no hay botones de línea y los campos no se editan req('RN-12')", () => {
    const { w } = mountFields({ readonly: true });

    expect(w.findAll("button")).toHaveLength(0);
    for (const input of w.findAll('input:not([type="checkbox"])')) {
      expect(input.attributes("readonly")).toBeDefined();
    }
  });

  it("un campo dudoso lleva su insignia y un campo con error, su mensaje req('RF-IN-05')", () => {
    const { w } = mountFields({
      infos: { number: { doubtful: true, n: 1, location: null } },
      errors: { "lines[0].amount": "Importe no válido" },
    });

    expect(w.get('[data-field="number"]').text()).toContain("Revisa este dato");
    expect(w.get('[data-field="lines[0].amount"]').text()).toContain("Importe no válido");
    expect(w.get('[data-field="issue_date"]').text()).not.toContain("Revisa este dato");
  });

  it("el asunto se ve con etiqueta, ayuda y máximo, tras el vencimiento req('RF-IN-06')", () => {
    const { w } = mountFields({ form: fromValues({ subject: "Reforma del baño" }) });

    const field = w.get('[data-field="subject"]');
    const input = field.get("input");
    expect((input.element as HTMLInputElement).value).toBe("Reforma del baño");
    expect(input.attributes("maxlength")).toBe("200");
    expect(field.get("label").text()).toBe("Asunto");
    expect(field.text()).toContain("Lo que el documento dice del trabajo u obra, si consta");
    expect(field.get("p").attributes("id")).toBe(input.attributes("aria-describedby"));
    const order = w.findAll("[data-field]").map((e) => e.attributes("data-field"));
    expect(order.indexOf("subject")).toBe(order.indexOf("due_date") + 1);
  });

  it("el asunto se edita y, sin entrada en fields, no lleva indicador req('RF-IN-06')", async () => {
    const { w, form } = mountFields({});

    await w.get('[data-field="subject"] input').setValue("Obra calle Mayor");

    expect(form.subject).toBe("Obra calle Mayor");
    expect(w.get('[data-field="subject"]').text()).not.toContain("Revisa este dato");
  });

  it("el asunto de confianza baja lleva la marca de revisión req('RF-IN-05')", () => {
    const { w } = mountFields({
      infos: { subject: { doubtful: true, n: 2, location: null } },
    });

    expect(w.get('[data-field="subject"]').text()).toContain("Revisa este dato");
  });

  it("el asunto con error del servidor muestra su mensaje req('RF-IN-06')", () => {
    const { w } = mountFields({ errors: { subject: "Asunto no válido" } });

    expect(w.get('[data-field="subject"]').text()).toContain("Asunto no válido");
  });

  it("no calcula ningún importe: lo escrito es lo que queda req('RF-IN-06')", async () => {
    const { w, form } = mountFields({});

    await w.get('[data-field="lines[0].amount"] input').setValue("999.99");

    expect(form.lines[0]!.amount).toBe("999.99");
    expect(form.total).toBe("");
  });
});
