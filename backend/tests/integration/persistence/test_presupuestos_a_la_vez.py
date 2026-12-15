"""Dos cambios a la vez sobre el mismo presupuesto, contra PostgreSQL (ADR-034).

Las dos peticiones leen la misma versión de bloqueo antes de que ninguna escriba
(``_reading_together``): es el caso que ``Quote.ensure_lock_version`` no ve y que
solo corta el ``UPDATE … WHERE lock_version`` del repositorio. Gana una; la otra
recibe ``QuoteModifiedError`` (409) y no deja ni evento ni tarea de indexado.
"""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from kapataz.application.use_cases.quotes.accept_quote import AcceptQuote
from kapataz.application.use_cases.quotes.common import QuoteDraftInput
from kapataz.application.use_cases.quotes.discard_quote_version import DiscardQuoteVersion
from kapataz.application.use_cases.quotes.reject_quote import RejectQuote
from kapataz.application.use_cases.quotes.revise_quote import ReviseQuote
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.application.use_cases.quotes.update_quote_draft import UpdateQuoteDraft
from kapataz.domain.billing.errors import QuoteModifiedError
from kapataz.domain.billing.quote import Quote, QuoteStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import add_account_user, add_customer, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.quote_support import add_quote

pytestmark = pytest.mark.req("RF-PR-04")

SENT_AT = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)
MAX_WAIT_S = 20


def _reading_together(factory, parties: int):
    """La misma unidad de trabajo, pero nadie sigue hasta que todos han leído el presupuesto."""
    barrier = asyncio.Barrier(parties)

    @asynccontextmanager
    async def open_unit_of_work():
        async with factory() as uow:
            read = uow.quotes.get

            async def read_and_wait(quote_id):
                quote = await read(quote_id)
                await barrier.wait()
                return quote

            uow.quotes.get = read_and_wait
            yield uow

    return open_unit_of_work


class _Scenario:
    def __init__(self, database, factory, *, sent: bool) -> None:
        self.database = database
        self.factory = factory
        self.tenant_id = asyncio.run(create_account(factory))
        self.user_id = asyncio.run(add_account_user(factory, self.tenant_id))
        customer_id = asyncio.run(add_customer(factory, self.tenant_id))
        self.quote = asyncio.run(
            add_quote(factory, self.tenant_id, customer_id, sent_at=SENT_AT if sent else None)
        )

    def race(self, *use_cases):
        """Lanza los casos de uso a la vez, todos con el mismo ``lock_version``."""

        async def run():
            together = _reading_together(self.factory, len(use_cases))
            calls = [self._call(use_case, together) for use_case in use_cases]
            async with asyncio.timeout(MAX_WAIT_S):
                return await asyncio.gather(*calls, return_exceptions=True)

        return asyncio.run(run())

    def _call(self, use_case, factory):
        lock_version = self.quote.lock_version
        if use_case is DiscardQuoteVersion:
            discard = DiscardQuoteVersion(factory, FakeSubscriptions())
            return discard.execute(self.tenant_id, self.quote.id, lock_version)
        action = use_case(factory, FrozenClock(LATER), FakeSubscriptions())
        if use_case is UpdateQuoteDraft:
            data = QuoteDraftInput(subject="Cambio a la vez")
            return action.execute(self.tenant_id, self.quote.id, lock_version, data)
        return action.execute(self.tenant_id, self.user_id, self.quote.id, lock_version)

    def stored(self) -> Quote:
        async def run():
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                return await uow.quotes.get(self.quote.id)

        quote = asyncio.run(run())
        assert quote is not None
        return quote

    def events(self) -> Counter[str]:
        rows = run_sql(
            self.database,
            APP_ROLE,
            "SELECT event_type FROM audit_events WHERE subject_id = :id",
            {"id": self.quote.id},
            tenant_id=self.tenant_id,
        )
        return Counter(row[0] for row in rows)

    def queued(self) -> int:
        [row] = run_sql(
            self.database,
            OWNER_ROLE,
            "SELECT count(*) FROM procrastinate.procrastinate_jobs WHERE args->>'quote_id' = :id",
            {"id": str(self.quote.id)},
        )
        return int(row[0])


def _one_winner(results):
    """Una sola petición gana; las demás reciben el 409, no otro error."""
    won = [result for result in results if not isinstance(result, BaseException)]
    lost = [result for result in results if isinstance(result, BaseException)]
    assert len(won) == 1, results
    assert {type(error) for error in lost} == {QuoteModifiedError}, lost
    return won[0].quote


def test_dos_envios_a_la_vez_envian_una_sola_vez(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=False)

    winner = _one_winner(scenario.race(SendQuote, SendQuote, SendQuote))

    assert scenario.stored() == winner
    assert winner.status is QuoteStatus.SENT
    assert scenario.events() == {"quote_sent": 1}
    assert scenario.queued() == 1


def test_editar_mientras_se_envia_no_cambia_lo_enviado(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=False)

    winner = _one_winner(scenario.race(SendQuote, UpdateQuoteDraft))

    stored = scenario.stored()
    assert stored == winner
    if stored.status is QuoteStatus.SENT:
        assert stored.current_version.lines == scenario.quote.current_version.lines
        assert (scenario.events(), scenario.queued()) == ({"quote_sent": 1}, 1)
    else:
        assert stored.current_version.subject == "Cambio a la vez"
        assert (scenario.events(), scenario.queued()) == ({}, 0)


def test_aceptar_y_rechazar_a_la_vez_deja_un_solo_resultado(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=True)

    winner = _one_winner(scenario.race(AcceptQuote, RejectQuote))

    assert scenario.stored().status is winner.status
    assert winner.status in {QuoteStatus.ACCEPTED, QuoteStatus.REJECTED}
    assert scenario.events() == {f"quote_{winner.status.value}": 1}


@pytest.mark.req("RF-PR-05")
def test_modificar_dos_veces_a_la_vez_crea_una_sola_version(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=True)

    _one_winner(scenario.race(ReviseQuote, ReviseQuote))

    stored = scenario.stored()
    assert [version.version for version in stored.versions] == [1, 2]
    assert stored.versions[0] == scenario.quote.current_version
    assert scenario.events() == {"quote_version_created": 1}


def test_aceptar_mientras_se_modifica_no_acepta_con_una_version_sin_enviar(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=True)

    _one_winner(scenario.race(AcceptQuote, ReviseQuote))

    stored = scenario.stored()
    if stored.status is QuoteStatus.ACCEPTED:
        assert [version.version for version in stored.versions] == [1]
    else:
        assert stored.status is QuoteStatus.DRAFT
        assert [version.is_sent for version in stored.versions] == [True, False]


def test_descartar_y_enviar_la_version_nueva_a_la_vez(database, app_factory):
    scenario = _Scenario(database, app_factory, sent=True)
    scenario.race(ReviseQuote)
    scenario.quote = scenario.stored()

    _one_winner(scenario.race(DiscardQuoteVersion, SendQuote))

    stored = scenario.stored()
    # Gane quien gane, queda enviado y sin versión a medias.
    assert stored.status is QuoteStatus.SENT
    assert all(version.is_sent for version in stored.versions)
