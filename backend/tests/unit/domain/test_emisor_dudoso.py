"""¿Propio o de un proveedor? La tabla de RN-14 con todos sus casos (ADR-036).

El clasificador propone la clase, pero los NIF deciden si se le cree: lo que
no casa, o no se puede comparar, va a revisión con «emisor dudoso».
"""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.customers.tax_id import TaxId, domestic_tax_id
from kapataz.domain.documents.issuer import DocumentSide, IssuerDoubt, issuer_doubt

pytestmark = pytest.mark.req("RN-14")

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_PROFESSIONAL = TaxId("12345678Z")
_SUPPLIER = "B12345674"
_OTHER_CUSTOMER = "X1234567L"
# Separadores con que se imprime o se lee un NIF.
_SEPARATORS = ("", " ", ".", "-", "/", "\N{NO-BREAK SPACE}", "\N{EN DASH}")

OWN, SUPPLIER = DocumentSide.OWN, DocumentSide.SUPPLIER


@pytest.mark.parametrize(
    ("side", "issuer", "recipient", "expected"),
    [
        # Propio: el emisor es el profesional, y el destinatario, otro o ninguno.
        (OWN, "12345678Z", _OTHER_CUSTOMER, None),
        (OWN, "12345678Z", None, None),
        # S9b-18: nadie se factura a sí mismo.
        (OWN, "12345678Z", "12345678Z", IssuerDoubt.RECIPIENT_IS_PROFESSIONAL),
        (OWN, "12345678Z", "ES 12.345.678-Z", IssuerDoubt.RECIPIENT_IS_PROFESSIONAL),
        # Un NIF del destinatario mal leído no coincide con nada: no es motivo.
        (OWN, "12345678Z", "12345678A", None),
        (OWN, None, _OTHER_CUSTOMER, IssuerDoubt.ISSUER_TAX_ID_MISSING),
        (OWN, _SUPPLIER, "12345678Z", IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL),
        # Un NIF mal leído no coincide con nada.
        (OWN, "12345678A", None, IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL),
        # De un proveedor: emisor con otro NIF y destinatario, si consta, el profesional.
        (SUPPLIER, _SUPPLIER, "12345678Z", None),
        (SUPPLIER, _SUPPLIER, None, None),
        (SUPPLIER, "FR12345678901", "12345678Z", None),
        (SUPPLIER, "ESB12345674", None, None),
        # Ni español válido ni de la UE: puede ser el del profesional, mal leído.
        (SUPPLIER, "12345678A", None, IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, "12345678A", "12345678Z", IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, "GB123456789", "12345678Z", IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        # S9b-10: con cifras leídas como letras parece de Eslovenia, Italia o Bulgaria.
        (SUPPLIER, "SI234567X", None, IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, "IT234567X", None, IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, "BG2345674", None, IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, "SIN NIF", None, IssuerDoubt.ISSUER_TAX_ID_NOT_VALID),
        (SUPPLIER, None, "12345678Z", IssuerDoubt.ISSUER_TAX_ID_MISSING),
        (SUPPLIER, "12345678Z", None, IssuerDoubt.ISSUER_IS_PROFESSIONAL),
        (SUPPLIER, "12345678Z", _SUPPLIER, IssuerDoubt.ISSUER_IS_PROFESSIONAL),
        (SUPPLIER, _SUPPLIER, _OTHER_CUSTOMER, IssuerDoubt.RECIPIENT_IS_NOT_PROFESSIONAL),
    ],
)
def test_tabla_de_propio_o_de_proveedor(
    side: DocumentSide, issuer: str | None, recipient: str | None, expected: IssuerDoubt | None
) -> None:
    doubt = issuer_doubt(
        side,
        issuer_tax_id=issuer,
        recipient_tax_id=recipient,
        professional_tax_id=_PROFESSIONAL,
    )
    assert doubt is expected


@pytest.mark.parametrize("side", list(DocumentSide))
@pytest.mark.parametrize(
    ("issuer", "recipient"),
    [("12345678Z", None), (_SUPPLIER, "12345678Z"), (None, None)],
)
def test_sin_nif_del_profesional_todo_es_dudoso(
    side: DocumentSide, issuer: str | None, recipient: str | None
) -> None:
    # ADR-036, «Decisiones de la fase 1», 1: también los propios.
    doubt = issuer_doubt(
        side, issuer_tax_id=issuer, recipient_tax_id=recipient, professional_tax_id=None
    )
    assert doubt is IssuerDoubt.NO_PROFESSIONAL_TAX_ID


def _dni(number: int) -> str:
    return f"{number:08d}{_DNI_LETTERS[number % 23]}"


@st.composite
def _printed(draw: st.DrawFn, value: str) -> str:
    """``value`` impreso con separadores, minúsculas y, a veces, como NIF-IVA («ES…»)."""
    chars = [draw(st.sampled_from(["", "ES", "es", "ES "]))]
    for char in value:
        chars.append(draw(st.sampled_from(_SEPARATORS)))
        chars.append(char.lower() if draw(st.booleans()) else char)
    return "".join(chars)


@given(
    st.integers(0, 99_999_999).map(_dni).flatmap(lambda nif: st.tuples(st.just(nif), _printed(nif)))
)
def test_el_nif_del_profesional_impreso_de_cualquier_forma_coincide(case: tuple[str, str]) -> None:
    nif, printed = case
    professional = TaxId(nif)
    assert domestic_tax_id(printed) == nif
    assert (
        issuer_doubt(
            OWN, issuer_tax_id=printed, recipient_tax_id=None, professional_tax_id=professional
        )
        is None
    )
    assert (
        issuer_doubt(
            OWN, issuer_tax_id=nif, recipient_tax_id=printed, professional_tax_id=professional
        )
        is IssuerDoubt.RECIPIENT_IS_PROFESSIONAL
    )
    assert (
        issuer_doubt(
            SUPPLIER,
            issuer_tax_id=_SUPPLIER,
            recipient_tax_id=printed,
            professional_tax_id=professional,
        )
        is None
    )
    assert (
        issuer_doubt(
            SUPPLIER, issuer_tax_id=printed, recipient_tax_id=None, professional_tax_id=professional
        )
        is IssuerDoubt.ISSUER_IS_PROFESSIONAL
    )


@given(st.text(max_size=30))
def test_domestic_tax_id_es_idempotente(raw: str) -> None:
    once = domestic_tax_id(raw)
    assert domestic_tax_id(once) == once


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ES B-12345674", "B12345674"),
        ("esb12345674", "B12345674"),
        ("B12345674", "B12345674"),
        # Un «ES» seguido de algo que no es un NIF válido se queda.
        ("ES12345678A", "ES12345678A"),
        ("FR12345678901", "FR12345678901"),
    ],
)
def test_el_nif_iva_espanol_es_el_mismo_nif(raw: str, expected: str) -> None:
    assert domestic_tax_id(raw) == expected
