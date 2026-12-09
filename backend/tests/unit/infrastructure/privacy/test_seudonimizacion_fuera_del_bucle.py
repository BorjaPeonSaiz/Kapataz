"""La seudonimización del chat, fuera del bucle de eventos y con tiempo máximo (S6-04, RN-11).

Sin el modelo de spaCy: se sustituye su capa (``_ner_spans``) por una que se
puede bloquear. Lo que se prueba es dónde corre y cuánto se la espera; el
resultado de spaCy lo prueban ``test_presidio_pseudonymizer`` y RNF-17.
"""

import asyncio
import threading
import time

import pytest

from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    KnownParty,
    PartyRole,
    PseudonymizationError,
)
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from kapataz.infrastructure.privacy.rules import Span

pytestmark = [pytest.mark.req("RN-11"), pytest.mark.req("RNF-16"), pytest.mark.owasp("LLM10")]

NAME = "Iris Rubio Hoz"
DICTIONARY = AccountDictionary((KnownParty(role=PartyRole.CUSTOMER, names=(NAME,)),))


class _BlockingNer(PresidioPseudonymizer):
    """La capa de spaCy sustituida: apunta su hilo y espera a ``release`` (como mucho 2 s)."""

    def __init__(self, *, loaded: bool, block: bool, **kwargs: float) -> None:
        super().__init__(**kwargs)
        if loaded:
            self._analyzer = object()
        self.release = threading.Event()
        if not block:
            self.release.set()
        self.threads: list[str] = []

    def _ner_spans(self, text: str) -> list[Span]:
        self.threads.append(threading.current_thread().name)
        self.release.wait(2)
        return []


async def _pseudonymize(adapter: PresidioPseudonymizer, text: str) -> str:
    prompt = await adapter.pseudonymize(text, dictionary=DICTIONARY, aliases=AliasTable())
    return prompt.text


def test_corre_en_su_propio_hilo_y_no_en_el_del_bucle():
    adapter = _BlockingNer(loaded=True, block=False, timeout=1.0)

    text = asyncio.run(_pseudonymize(adapter, f"Factura para {NAME}"))

    assert NAME not in text
    [thread] = adapter.threads
    assert thread.startswith("seudonimizacion")
    assert thread != threading.main_thread().name


def test_si_pasa_de_su_tiempo_falla_cerrado_y_el_bucle_sigue_atendiendo():
    adapter = _BlockingNer(loaded=True, block=True, timeout=0.05)
    ticks: list[float] = []

    async def scenario() -> PseudonymizationError | None:
        async def ticker() -> None:
            while True:
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.005)

        running = asyncio.create_task(ticker())
        try:
            await _pseudonymize(adapter, f"Factura para {NAME}")
        except PseudonymizationError as error:
            return error
        finally:
            running.cancel()
            adapter.release.set()
        return None

    started = time.perf_counter()
    error = asyncio.run(scenario())
    elapsed = time.perf_counter() - started

    assert error is not None
    assert NAME not in str(error)
    assert elapsed < 1.0
    # Mientras el hilo estaba bloqueado, el bucle atendía otras tareas.
    assert len(ticks) >= 3


def test_la_primera_llamada_que_carga_el_modelo_tiene_mas_tiempo():
    adapter = _BlockingNer(loaded=False, block=False, timeout=0.01, first_timeout=2.0)

    async def scenario() -> str:
        # La capa tarda más que ``timeout``, pero es la primera (sin modelo cargado).
        adapter.release.clear()
        timer = asyncio.get_running_loop().call_later(0.1, adapter.release.set)
        try:
            return await _pseudonymize(adapter, "hola")
        finally:
            timer.cancel()

    assert asyncio.run(scenario()) == "hola"


def test_sin_tiempo_maximo_espera_lo_que_haga_falta():
    # La ingesta del worker: la tarea tiene su propio tiempo máximo.
    adapter = _BlockingNer(loaded=True, block=True)

    async def scenario() -> str:
        timer = asyncio.get_running_loop().call_later(0.1, adapter.release.set)
        try:
            return await _pseudonymize(adapter, "hola")
        finally:
            timer.cancel()

    assert asyncio.run(scenario()) == "hola"


@pytest.mark.parametrize("kwargs", [{"timeout": 0.0}, {"timeout": 1.0, "first_timeout": -1.0}])
def test_los_tiempos_maximos_son_positivos(kwargs):
    with pytest.raises(ValueError, match="positivos"):
        PresidioPseudonymizer(**kwargs)
