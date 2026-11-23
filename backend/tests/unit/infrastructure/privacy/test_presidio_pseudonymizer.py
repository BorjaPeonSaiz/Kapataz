"""PresidioPseudonymizer con el modelo real de spaCy (RN-11, RNF-17, ADR-030).

Cargar el modelo cuesta unos segundos: se comparte entre las pruebas del módulo.
"""

import asyncio
import json

import pytest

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
        spacy.cli, "download", lambda *_a, **_k: pytest.fail("no se descarga en ejecución")
    )
    with pytest.raises(PseudonymizationError, match="no está instalado"):
        PresidioPseudonymizer().load()


def test_filtro_de_precision():
    assert module.accept_entity_piece("Lucía Ferrándiz")
    assert not module.accept_entity_piece("PA-2025-0001")
    assert not module.accept_entity_piece("Total")
    assert not module.accept_entity_piece("solera de hormigón")
    assert not module.accept_entity_piece("［CLIENTE_1］")
