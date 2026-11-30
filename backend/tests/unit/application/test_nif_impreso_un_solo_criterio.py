"""El NIF leído por el modelo y el corregido por el usuario se normalizan igual (RF-IN-08).

Si no, un mismo NIF escrito con un tabulador o una barra enlazaría con un
cliente al venir del modelo y con otro (o con ninguno) al corregirlo.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from kapataz.application.interpretation.mapping import to_extraction
from kapataz.application.ports.pseudonymizer import AliasTable
from kapataz.application.use_cases.documents.correct_extraction import (
    CorrectExtraction,
    ExtractionCorrection,
    PartyCorrection,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.tax_id import normalize_printed_tax_id
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import ExtractionId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.interpretation_support import extraction_output, f
from tests.unit.domain.document_factories import LATER, in_review

NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
PRINTED = [
    "12345678Z",
    "12.345.678-z",
    "12345678\tZ",
    "12 345\n678 Z",
    "12 345 678Z",
    "b/1234567/4",
    "B-39.145/198",
    "fr 123 456 789 01",
]


def _from_model(printed: str) -> str | None:
    output = extraction_output(
        cliente={"nombre": f("Cliente"), "nif": f(printed), "domicilio": f()},
    )
    extraction = to_extraction(
        output,
        kind=DocumentKind.INVOICE,
        aliases=AliasTable(),
        extraction_id=ExtractionId(uuid4()),
        created_at=NOW,
    )
    return extraction.customer.tax_id.value


def _from_review(printed: str) -> str | None:
    factory = MemoryUnitOfWorkFactory()
    tenant_id = TenantId(uuid4())
    document = replace(in_review(), tenant_id=tenant_id)
    factory.state.documents[document.id] = document
    use_case = CorrectExtraction(factory, FrozenClock(LATER), FakeSubscriptions())
    correction = ExtractionCorrection(
        issuer=PartyCorrection(), customer=PartyCorrection(name="Cliente", tax_id=printed)
    )
    corrected = asyncio.run(use_case.execute(tenant_id, document.id, correction))
    assert corrected.extraction is not None
    return corrected.extraction.customer.tax_id.value


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize("printed", PRINTED)
def test_el_modelo_y_la_correccion_normalizan_igual_el_nif(printed: str) -> None:
    expected = normalize_printed_tax_id(printed)

    assert _from_model(printed) == expected
    assert _from_review(printed) == expected
