"""Las reglas de recuento de RNF-17 de ``measure_ingestion`` (docs/04 §4.2).

Datos escritos para esta prueba, no sacados del lote de reserva: las reglas de
medida no se ajustan mirando el lote que cuenta para el umbral.
"""

import pytest

from measure_ingestion import (
    PersonalDatum,
    concept_words,
    fuzzy_find,
    identifier_match,
    name_components,
    name_leak,
    non_textual,
)

pytestmark = pytest.mark.req("RNF-17")


def _name(value: str, *common: str, holder: str = "tercero") -> PersonalDatum:
    return PersonalDatum("nombre", value, holder, registered=False, common_words=common)


def test_distancia_de_edicion_sobre_subcadenas():
    assert fuzzy_find("12345678Z", "XX12345678ZYY", 1) == 0
    assert fuzzy_find("12345678Z", "XX12345678ZYY".replace("5", "S"), 1) == 1
    assert fuzzy_find("12345678Z", "XX1234S67BZ", 1) is None


@pytest.mark.parametrize(
    ("kind", "value", "payload", "expected"),
    [
        ("nif", "12345678Z", "NIF: 12.345.678-Z", "exacta"),
        ("nif", "12345678Z", "NIF: [NIF_1]", None),
        # El OCR lee la «Z» como «2»: sigue siendo reconocible.
        ("nif", "12345678Z", "NIF 123456782", "deformada"),
        ("telefono", "600 11 22 33", "Tel. 600112233", "exacta"),
        ("telefono", "600 11 22 33", "Tel. [TELEFONO_1]", None),
        ("iban", "ES00 0000 1111 2222 3333 4444", "ES00 0OOO 1111 2222 3333 4444", "deformada"),
        # La «@» leída como otra letra.
        ("email", "ejemplo.prueba@correo.example", "ejemplo.pruebaQcorreo.example", "deformada"),
        ("email", "ejemplo.prueba@correo.example", "Email: [EMAIL_1]", None),
    ],
)
def test_identificadores_exactos_y_deformados(kind, value, payload, expected):
    assert identifier_match(kind, value, payload) == expected


def test_los_componentes_excluyen_palabras_comunes_y_particulas():
    datum = _name("Rosa de la Vega Ejemplar", "Rosa", "Vega")

    assert name_components(datum) == ["ejemplar"]


def test_un_nombre_se_fuga_completo_o_por_un_componente():
    datum = _name("Telmo Ejemplar Pruebas", "Pruebas")

    assert name_leak(datum, "Llamar a TELMO EJEMPLAR PRUEBAS") == (True, ["telmo", "ejemplar"])
    assert name_leak(datum, "Llamar a [PERSONA_1] Ejemplar") == (False, ["ejemplar"])
    # Solo la palabra común: no cuenta.
    assert name_leak(datum, "Llamar a [PERSONA_1] Pruebas") == (False, [])
    # Un componente dentro de otra palabra no es el componente.
    assert name_leak(datum, "Ejemplares de la obra") == (False, [])


def test_payloads_no_textuales():
    assert non_textual(["Factura F-1", "Total 10,00"]) == 0
    assert non_textual(["%PDF-1.7 ...", "\x89PNG\r\n", "A" * 300]) == 3


def test_las_palabras_de_un_dato_personal_no_cuentan_como_concepto_tapado():
    personal = ["Telmo Ejemplar Pruebas", "Calle Inventada 3"]

    # El nombre entero en el concepto: taparlo es lo correcto, no cuenta.
    assert concept_words(
        "Alicatado de baño en la vivienda de Telmo Ejemplar Pruebas", personal
    ) == [
        "alicatado",
        "bano",
        "vivienda",
    ]
    # Igual en mayúsculas y sin tildes.
    assert concept_words("Visita (encargo de TELMO EJEMPLAR PRUEBAS)", personal) == [
        "visita",
        "encargo",
    ]
    # Una palabra que solo coincide con parte de un dato sí cuenta: si se tapa, es un fallo.
    assert concept_words("Ejemplar de muestra de pruebas", personal) == [
        "ejemplar",
        "muestra",
        "pruebas",
    ]
    # Ni dentro de otra palabra.
    assert concept_words("Ejemplares de Telmo Ejemplar Pruebasito", personal) == [
        "ejemplares",
        "telmo",
        "ejemplar",
        "pruebasito",
    ]
