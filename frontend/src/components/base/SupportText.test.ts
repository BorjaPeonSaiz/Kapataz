import { afterEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { mailto, supportEmail } from "@/lib/support";
import BaseAlert from "./BaseAlert.vue";
import SupportText from "./SupportText.vue";

afterEach(() => (supportEmail.value = null));

describe("«Escríbenos» (docs/11 §12)", () => {
  it("sin dirección de soporte, el texto se queda igual req('RF-SA-08')", () => {
    const w = mount(SupportText, { props: { text: "Si sigue fallando, escríbenos." } });
    expect(w.find("a").exists()).toBe(false);
    expect(w.text()).toBe("Si sigue fallando, escríbenos.");
  });

  it("con dirección, la palabra es un enlace de correo y el texto no cambia req('RF-SA-08')", () => {
    supportEmail.value = "soporte@example.com";
    for (const text of ["Si sigue fallando, escríbenos.", "Escríbenos y te ayudamos."]) {
      // Dentro de un párrafo, como en la app: suelto, text() recorta cada trozo.
      const w = mount({
        components: { SupportText },
        template: `<p><SupportText text="${text}" /></p>`,
      });
      expect(w.get("a").attributes("href")).toBe("mailto:soporte@example.com");
      expect(w.get("a").text().toLowerCase()).toBe("escríbenos");
      expect(w.text()).toBe(text);
    }
  });

  it("vale para los avisos, y los que no lo dicen no llevan enlace req('RF-SA-08')", () => {
    supportEmail.value = "soporte@example.com";
    const alert = (title: string) => mount(BaseAlert, { props: { title } }).find("a").exists();
    expect(alert("No se ha podido guardar. Escríbenos.")).toBe(true);
    expect(alert("No se ha podido guardar.")).toBe(false);
  });

  it("una dirección rara no añade asunto ni destinatarios al enlace req('RF-SA-08')", () => {
    expect(mailto("a?cc=b@example.com")).toBe("mailto:a%3Fcc%3Db@example.com");
  });
});
