"""«Mis datos»: cuándo no cambian el NIF y la serie (D2 y D4, ``docs/08`` §4)."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from kapataz.application.use_cases.professional.common import ProfessionalView
from kapataz.application.use_cases.professional.get_professional import GetProfessional
from kapataz.application.use_cases.professional.save_professional import (
    ProfessionalData,
    SaveProfessional,
)
from kapataz.domain.billing.errors import SeriesNotAvailableError
from kapataz.domain.billing.numbering import Series
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.settings.professional import TaxIdLockedError
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import ISSUER_ADDRESS, ISSUER_TAX_ID, DirectIssue, issuable_drafts
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RF-CF-01")]

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)
NEXT_YEAR = datetime(2027, 1, 1, 10, tzinfo=UTC)
DATA = ProfessionalData(
    name="Reformas Ejemplo",
    trade_name=None,
    tax_id=ISSUER_TAX_ID,
    address=ISSUER_ADDRESS,
    phone=None,
    email=None,
    iban=None,
    payment_days=30,
    invoice_series=Series.invoices(),
)


class Scene:
    """Una cuenta con sus datos guardados una vez (``lock_version`` 1) y un borrador."""

    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.tenant_id, [self.draft] = asyncio.run(issuable_drafts(self.factory, 1))

    def issue(self) -> None:
        issue = DirectIssue(self.factory, FrozenClock(NOW))
        asyncio.run(issue.execute(self.tenant_id, self.draft))

    def imported(self, *numbers: str) -> None:
        self.factory.billing_queries.printed_numbers = numbers

    def read(self, at: datetime = NOW) -> ProfessionalView:
        return asyncio.run(GetProfessional(self.factory, FrozenClock(at)).execute(self.tenant_id))

    def save(
        self, *, lock_version: int = 1, at: datetime = NOW, **changes: Any
    ) -> ProfessionalView:
        save = SaveProfessional(self.factory, FrozenClock(at), FakeSubscriptions())
        data = replace(DATA, **changes)
        return asyncio.run(save.execute(self.tenant_id, data, lock_version=lock_version))


@pytest.mark.req("RN-F-02")
def test_sin_facturas_emitidas_el_nif_y_la_serie_cambian():
    scene = Scene()
    view = scene.save(tax_id=TaxId("00000000T"), invoice_series=Series("A"))

    assert view.professional is not None
    assert view.professional.tax_id == TaxId("00000000T")
    assert (view.tax_id_locked, view.series_locked) == (False, False)
    assert str(view.next_number) == "A-2026-0001"


@pytest.mark.req("RN-F-02")
@pytest.mark.parametrize("new", [TaxId("00000000T"), None])
def test_con_facturas_emitidas_el_nif_no_cambia(new):
    scene = Scene()
    scene.issue()
    assert scene.read().tax_id_locked
    with pytest.raises(TaxIdLockedError):
        scene.save(tax_id=new)
    # Lo demás sí: el bloqueo es del NIF.
    changed = scene.save(name="Reformas Ejemplo S. L.", payment_days=15)
    assert changed.professional is not None
    assert changed.professional.payment_days == 15


@pytest.mark.req("RN-F-01")
def test_la_serie_con_facturas_del_anio_no_cambia_hasta_el_siguiente():
    scene = Scene()
    scene.issue()
    view = scene.read()
    assert (view.series_locked, str(view.next_number)) == (True, "F-2026-0002")
    with pytest.raises(SeriesNotAvailableError):
        scene.save(invoice_series=Series("A"))

    assert not scene.read(NEXT_YEAR).series_locked
    next_year = scene.save(invoice_series=Series("A"), at=NEXT_YEAR)
    assert str(next_year.next_number) == "A-2027-0001"


@pytest.mark.req("RN-F-01")
def test_si_la_serie_parece_la_del_historico_avisa_y_propone_otra_libre():
    scene = Scene()
    scene.imported("F-2026/12", "K-7")
    clash = scene.read().clash

    assert clash is not None
    assert (clash.example, clash.proposed) == ("F-2026/12", Series("FK"))
    # Guardar sin cambiarla vale (solo avisa); cambiarla a otra ocupada, no.
    assert scene.save(name="Otro Nombre").clash is not None
    with pytest.raises(SeriesNotAvailableError):
        scene.save(invoice_series=Series("K"), lock_version=2)
    assert scene.save(invoice_series=Series("FK"), lock_version=2).clash is None


@pytest.mark.req("RN-F-01")
def test_una_serie_en_uso_que_choca_con_el_historico_se_puede_cambiar():
    # Con ella ya no se emite: sin poder cambiarla, no habría salida hasta enero.
    scene = Scene()
    scene.issue()
    scene.imported("F-2026/12")
    view = scene.read()

    assert view.clash is not None
    assert not view.series_locked
    changed = scene.save(invoice_series=Series("FK"))
    assert (str(changed.next_number), changed.clash) == ("FK-2026-0001", None)


@pytest.mark.parametrize("lock_version", [0, 2])
def test_un_guardado_sobre_una_copia_antigua_se_rechaza(lock_version):
    scene = Scene()
    with pytest.raises(DataModifiedError):
        scene.save(lock_version=lock_version)


def test_el_primer_guardado_parte_de_cero():
    scene = Scene()
    scene.factory.state.professionals.clear()
    with pytest.raises(DataModifiedError):
        scene.save(lock_version=1)
    view = scene.save(lock_version=0)
    assert view.professional is not None
    assert view.professional.lock_version == 1


@pytest.mark.req("RN-F-07")
def test_guardar_bloquea_la_cabeza_de_la_cadena_como_la_emision():
    scene = Scene()
    scene.factory.lock_log.clear()
    scene.save()
    # Así una emisión a la vez no numera con la serie que se está cambiando.
    assert scene.factory.lock_log == ["chain_head"]


def test_los_datos_no_salen_en_el_repr():
    text = repr(replace(DATA, trade_name="Electricidad Ejemplo"))
    for personal in ("Reformas", "Electricidad", "12345678Z", "Calle Mayor"):
        assert personal not in text
