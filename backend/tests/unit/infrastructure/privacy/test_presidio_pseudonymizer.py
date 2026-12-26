"""PresidioPseudonymizer con el modelo real de spaCy (RN-11, RNF-17, ADR-030).

Cargar el modelo cuesta unos segundos: se comparte entre las pruebas del módulo.
"""

import asyncio
import json
from datetime import date

import pytest

from kapataz.application.agent.figures import FigureBook
from kapataz.application.agent.privacy import ChatPrivacy
from kapataz.application.agent.references import RefTable
from kapataz.application.agent.results import ToolOutput, ToolValue, UntrustedText, render_result
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    KnownParty,
    PartyRole,
    PseudonymizationError,
)
from kapataz.infrastructure.privacy import presidio_pseudonymizer as module
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer

pytestmark = pytest.mark.req("RN-11")

DICTIONARY = AccountDictionary(
    (KnownParty(role=PartyRole.PROFESSIONAL, names=("Victoriano Garrido Sandoval",)),)
)


@pytest.fixture(scope="module")
def pseudonymizer() -> PresidioPseudonymizer:
    adapter = PresidioPseudonymizer()
    adapter.load()
    return adapter


def _run(adapter: PresidioPseudonymizer, text: str) -> tuple[str, AliasTable]:
    table = AliasTable()
    prompt = asyncio.run(adapter.pseudonymize(text, dictionary=DICTIONARY, aliases=table))
    return prompt.text, table


@pytest.mark.req("RNF-17")
def test_nombres_no_registrados_en_texto_libre(pseudonymizer):
    text = (
        "Reforma del baño en casa de Lucía Ferrándiz Olmos, en Torrelavega.\n"
        "Hablé con Ignacio Berrocal Ruiz para coordinar la entrega del material.\n"
        "Fdo.: Victoriano Garrido Sandoval"
    )
    output, table = _run(pseudonymizer, text)
    for word in ("Lucía", "Ferrándiz", "Ignacio", "Berrocal", "Victoriano"):
        assert word not in output
    assert "[PROFESIONAL_1]" in output
    assert table.restore(output) == text


def test_conserva_numeros_importes_y_conceptos(pseudonymizer):
    text = (
        "Presupuesto número: PA-2025-0001\nFecha: 8 de enero de 2025\n"
        "Solera de hormigón 151 m² 18,15 € 2.740,65 €\n"
        "AL012 Colocación de bordillo 44 m 16,94 € 745,36 €\n"
        "Peón de albañil 50 h 21,50 € 1.075,00 €\n"
        "- Cemento gris en saco de 25 kg: 10 saco a 6,98 euros\n"
        "Total: 5.081,01 €"
    )
    output, _ = _run(pseudonymizer, text)
    assert output == text


def test_direccion_partida_por_otro_dato_se_sustituye_entera(pseudonymizer):
    # El teléfono gana a la dirección que lo rodea; los dos trozos de la
    # dirección, con cifras, se sustituyen igualmente (el filtro de precisión
    # es solo para las entidades de spaCy).
    output, _ = _run(pseudonymizer, "Obra en Calle Mayor 5, tel 612 345 678, 28013 Madrid")
    for fragment in ("Mayor", "612", "28013", "Madrid"):
        assert fragment not in output
    assert "[TELEFONO_1]" in output


def test_mismo_ambito_mismos_seudonimos_entre_llamadas(pseudonymizer):
    table = AliasTable()
    first = asyncio.run(
        pseudonymizer.pseudonymize(
            "Llamó Lucía Ferrándiz Olmos.", dictionary=DICTIONARY, aliases=table
        )
    )
    second = asyncio.run(
        pseudonymizer.pseudonymize(
            "Lucía Ferrándiz Olmos pagó.", dictionary=DICTIONARY, aliases=table
        )
    )
    [alias] = [a for a in table if "Lucía" in a.value]
    assert alias.label in first.text
    assert alias.label in second.text


@pytest.mark.owasp("A10")
def test_a10_seudonimizacion_falla_cerrada(monkeypatch, captured_logs):
    adapter = PresidioPseudonymizer()

    def broken_analyzer() -> object:
        msg = "fallo interno con Lucía Ferrándiz dentro del mensaje"
        raise RuntimeError(msg)

    monkeypatch.setattr(module, "_build_analyzer", broken_analyzer)
    table = AliasTable()
    with pytest.raises(PseudonymizationError) as raised:
        asyncio.run(
            adapter.pseudonymize("Factura de Lucía Ferrándiz", dictionary=DICTIONARY, aliases=table)
        )
    # Ni el texto ni el mensaje de la excepción original salen en el error ni en los logs.
    assert "Lucía" not in str(raised.value)
    assert raised.value.__cause__ is None
    logs = captured_logs.getvalue()
    assert "Lucía" not in logs
    assert [json.loads(line)["motivo"] for line in logs.splitlines()] == ["RuntimeError"]


def test_modelo_ausente_falla_cerrado_sin_descargar(monkeypatch):
    import spacy  # noqa: PLC0415

    monkeypatch.setattr(spacy.util, "is_package", lambda _name: False)
    monkeypatch.setattr(
        "spacy.cli.download", lambda *_a, **_k: pytest.fail("no se descarga en ejecución")
    )
    with pytest.raises(PseudonymizationError, match="no está instalado"):
        PresidioPseudonymizer().load()


def test_filtro_de_precision():
    assert module.accept_entity_piece("Lucía Ferrándiz")
    assert not module.accept_entity_piece("PA-2025-0001")
    assert not module.accept_entity_piece("Total")
    assert not module.accept_entity_piece("solera de hormigón")
    assert not module.accept_entity_piece("［CLIENTE_1］")


# ------------------------------------------------------------ nombres en mayúsculas y vecinos
# Nombres inventados para estas pruebas: no salen de ningún lote sintético.


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize(
    "text",
    [
        "Administradora de la finca: TEODORA QUINTANILLA ARBÓS. Pide copia de las facturas.",
        "Pendiente: llamar a GUMERSINDO VILLALBA ORTUÑO para confirmar la fecha.",
        "Contacto en obra: HERMENEGILDA SOLANA PUIGVERT, que abre por las mañanas.",
    ],
)
def test_nombres_enteros_en_mayusculas(pseudonymizer, text):
    output, table = _run(pseudonymizer, text)

    name = next(part for part in text.split() if part.isupper() and len(part) > 4)
    assert name not in output
    assert table.restore(output) == text
    # Solo se tapa el nombre: el resto de la frase sigue igual.
    assert output.startswith(text.split(":")[0])


def test_las_mayusculas_de_los_rotulos_no_son_nombres(pseudonymizer):
    text = (
        "FACTURA N.º F-2025-0042\nTOTAL FACTURA (EUR) 1.210,00\n"
        "PRESUPUESTO PA-2025-0003\nALBARÁN DE ENTREGA\nINVERSIÓN DEL SUJETO PASIVO\n"
        "Base imponible % IVA Cuota IVA\nEmisor Facturar a\nNúmero Fecha Cód. cliente\n"
        # Los de un proveedor: sin el título, Claude no sabe que es un abono o una tarifa.
        "FACTURA DE ABONO\nTARIFA DE PRECIOS\nRef. Artículo Cantidad Precio"
    )
    output, _ = _run(pseudonymizer, text)

    assert output == text


def test_una_entidad_incompleta_tapa_a_sus_vecinos():
    text = "Contacto: TEODORA QUINTANILLA ARBÓS, en el portal."
    start = text.index("QUINTANILLA")

    assert module.extend_to_neighbours(text, start, start + len("QUINTANILLA")) == (
        text.index("TEODORA"),
        text.index(","),
    )


def test_los_vecinos_paran_en_el_vocabulario_la_linea_y_el_estilo():
    text = "Factura Gumersindo Villalba\nOrtuño TOTAL"
    start = text.index("Villalba")
    # «Factura» es vocabulario; «Ortuño» está en otra línea.
    assert module.extend_to_neighbours(text, start, start + len("Villalba")) == (
        text.index("Gumersindo"),
        start + len("Villalba"),
    )
    mixed = "Visita de Gumersindo VILLALBA"
    start = mixed.index("Gumersindo")
    assert module.extend_to_neighbours(mixed, start, start + len("Gumersindo")) == (
        start,
        start + len("Gumersindo"),
    )
    # Un nombre de tres palabras ya está completo: no se extiende a la columna de al lado.
    columns = "Teodora Quintanilla Arbós Comunidad Valle"
    assert module.extend_to_neighbours(columns, 0, len("Teodora Quintanilla Arbós")) == (
        0,
        len("Teodora Quintanilla Arbós"),
    )


def test_title_caps_conserva_la_longitud():
    text = "Llamar a ÍÑIGO ÁLVAREZ (IVA 21 %) — Ⅻ ß"

    titled = module.title_caps(text)

    assert len(titled) == len(text)
    assert "Íñigo Álvarez" in titled
    assert "(Iva 21 %)" in titled


def test_filtro_de_vocabulario():
    assert module.accept_entity_piece("TEODORA QUINTANILLA")
    for piece in (
        "Emisor Facturar",
        "FACTURA N",
        "la Ley",
        "Luminaria LED",
        "EUR",
        "Asunto: Reforma",
    ):
        assert not module.accept_entity_piece(piece), piece


# Nombres inventados que spaCy reconoce en una frase y, la mayoría, no dentro de un JSON (S7-01).
_NEW_CUSTOMERS = (
    *("Ignacio Berrocal Ruiz", "Bernardo Quintana", "Marisa", "Paco", "Andrés del Río"),
    *("María del Carmen de la Fuente", "Iker Etxeberria", "Aitana Sanz", "Encarna Cuevas"),
    *("Mohamed El Amrani", "Ionela Popescu", "Zhang Wei", "Pilar Iglesias", "Olga Blanco"),
    *("Saturnino Calzada", "LUCÍA FERRÁNDIZ", "ANTONIO MADERA", "Raquel Baños", "Hugo Luz"),
)


def _proposal_result(name: str, place: str) -> str:
    line: dict[str, ToolValue] = {
        "concepto": UntrustedText(f"Punto de luz para {name} en {place}"),
        "cantidad": 3,
    }
    output = ToolOutput(
        {"cliente": UntrustedText(name), "cliente_nuevo": True, "lineas": [line]}, row_count=1
    )
    return render_result(
        "proponer_presupuesto", "r1", output, refs=RefTable(), figures=FigureBook()
    )


@pytest.mark.req("RNF-17")
@pytest.mark.owasp("LLM02")
def test_lo_tapado_en_el_mensaje_no_vuelve_en_claro_en_el_resultado(pseudonymizer):
    detected = 0
    for name in _NEW_CUSTOMERS:
        privacy = ChatPrivacy(pseudonymizer, AccountDictionary())
        message = asyncio.run(
            privacy.message(
                f"Hazme un presupuesto para {name}: tres puntos de luz en Torrelavega",
                today=date(2026, 12, 15),
            )
        )
        if name in message.text:
            continue  # No detectarlo en el mensaje es el riesgo aceptado de ADR-030.
        detected += 1
        result = asyncio.run(privacy.tool_result(_proposal_result(name, "Torrelavega")))
        assert name not in result.text
        assert "Torrelavega" not in result.text
        assert "Punto de luz para [" in result.text
    assert detected >= len(_NEW_CUSTOMERS) - 1
