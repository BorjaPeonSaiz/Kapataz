"""Salidas sintéticas del modelo para las pruebas de la clasificación y la extracción (ADR-008).

Son respuestas escritas a mano, no grabadas de la API: la factura del
escenario «Extracción que no cuadra», cuadrando (cuadro eléctrico 1 × 800,00
y cableado 20 × 10,00; base 1.000,00 €, IVA del 21 % 210,00 € y total
1.210,00 €), con los datos personales como seudónimos. Cada prueba cambia
solo lo que comprueba.
"""

from typing import Any

from kapataz.application.interpretation.schemas import ClassificationOutput, ExtractionOutput
from kapataz.application.ports.pseudonymizer import AccountDictionary, KnownParty, PartyRole

# NIF sintéticos con el dígito de control correcto (ADR-020).
PROFESSIONAL_NAME = "Instalaciones Ejemplo Norte SL"
PROFESSIONAL_NIF = "B12345674"
CUSTOMER_NAME = "Marta Ejemplo Prueba"
CUSTOMER_NIF = "12345678Z"
CUSTOMER_ADDRESS = "Calle Falsa 123, Santander"

INVOICE_PAGE = (
    f"FACTURA F-2026-0007\n"
    f"{PROFESSIONAL_NAME} - NIF {PROFESSIONAL_NIF}\n"
    f"Cliente: {CUSTOMER_NAME} - NIF {CUSTOMER_NIF}\n"
    f"Domicilio: {CUSTOMER_ADDRESS}\n"
    "Fecha: 12/03/2026\n"
    "Cuadro eléctrico 1 ud 800,00 800,00\n"
    "Cableado 20 m 10,00 200,00\n"
    "Base imponible 1.000,00\n"
    "IVA 21 % 210,00\n"
    "Total 1.210,00 €"
)


def dictionary() -> AccountDictionary:
    return AccountDictionary(
        (
            KnownParty(
                role=PartyRole.PROFESSIONAL,
                names=(PROFESSIONAL_NAME,),
                tax_ids=(PROFESSIONAL_NIF,),
            ),
            KnownParty(
                role=PartyRole.CUSTOMER,
                names=(CUSTOMER_NAME,),
                tax_ids=(CUSTOMER_NIF,),
                addresses=(CUSTOMER_ADDRESS,),
            ),
        )
    )


class StaticDictionary:
    """``AccountDictionarySource`` con un diccionario fijo; apunta qué cuentas se piden."""

    def __init__(self, value: AccountDictionary | None = None) -> None:
        self._value = value if value is not None else dictionary()
        self.tenants: list[object] = []

    async def for_tenant(self, tenant_id):
        self.tenants.append(tenant_id)
        return self._value


def f(value: str = "", confidence: str = "alta") -> dict[str, str]:
    return {"valor": value, "confianza": confidence}


def line(
    concept: str, quantity: str, unit: str, price: str, amount: str, **overrides: Any
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "concepto": f(concept),
        "referencia": f(),
        "cantidad": f(quantity),
        "unidad": f(unit),
        "precio_unitario": f(price),
        "descuento": f(),
        "importe": f(amount),
        "tipo_iva": f(),
    }
    data.update(overrides)
    return data


def extraction_data(**overrides: Any) -> dict[str, Any]:
    """La factura que cuadra, como la devolvería el modelo (seudónimos incluidos)."""
    data: dict[str, Any] = {
        "emisor": {"nombre": f("[PROFESIONAL_1]"), "nif": f("[NIF_1]"), "domicilio": f()},
        "cliente": {
            "nombre": f("[CLIENTE_1]"),
            "nif": f("[NIF_2]"),
            "domicilio": f("[DIRECCION_1]"),
        },
        "numero": f("F-2026-0007"),
        "fecha": f("2026-03-12"),
        "valido_hasta": f(),
        "vencimiento": f(),
        # La factura del escenario no imprime asunto.
        "asunto": f(),
        "lineas": [
            line("Cuadro eléctrico", "1", "ud", "800.00", "800.00"),
            line("Cableado", "20", "m", "10.00", "200.00"),
        ],
        "desglose_iva": [{"tipo": f("21"), "base": f("1000.00"), "cuota": f("210.00")}],
        "inversion_sujeto_pasivo": f("no"),
        "retencion_irpf": {"tipo": f(), "importe": f()},
        "retencion_garantia": {"tipo": f(), "importe": f()},
        "total": f("1210.00"),
        "liquido_a_percibir": f(),
        "paginas_con_instrucciones": [],
    }
    data.update(overrides)
    return data


def extraction_output(**overrides: Any) -> ExtractionOutput:
    return ExtractionOutput.model_validate(extraction_data(**overrides))


def classification_output(
    document_class: str = "factura", other_kind: str = "no_aplica", pages: list[int] | None = None
) -> ClassificationOutput:
    return ClassificationOutput.model_validate(
        {
            "clase": document_class,
            "tipo_de_otro": other_kind,
            "paginas_con_instrucciones": pages or [],
        }
    )
