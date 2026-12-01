"""F-04: Argon2 con un límite de cálculos a la vez y de cálculos esperando."""

import asyncio
import threading

import pytest

from kapataz.application.ports.security import PasswordHasherBusyError
from kapataz.infrastructure.security.argon2_hasher import (
    MAX_CONCURRENT_HASHES,
    MAX_WAITING_HASHES,
    Argon2PasswordHasher,
)

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A07")]

_WAIT_SECONDS = 5


class _Gate:
    """Sustituye al argon2 real: cada cálculo espera a que se abra la puerta."""

    def __init__(self) -> None:
        self.opened = threading.Event()
        self.running = 0
        self.peak = 0
        self._lock = threading.Lock()

    def hash(self, plain: str) -> str:
        with self._lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        try:
            assert self.opened.wait(_WAIT_SECONDS)
            return f"hash-{plain}"
        finally:
            with self._lock:
                self.running -= 1


def _gated(max_concurrent: int, max_waiting: int) -> tuple[Argon2PasswordHasher, _Gate]:
    hasher = Argon2PasswordHasher(
        time_cost=1, memory_cost_kib=64, max_concurrent=max_concurrent, max_waiting=max_waiting
    )
    gate = _Gate()
    hasher._hasher = gate  # type: ignore[assignment]
    return hasher, gate


async def _until(condition) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no se llegó al estado esperado")


def test_rechaza_al_momento_lo_que_no_cabe_ni_en_la_espera():
    hasher, gate = _gated(max_concurrent=2, max_waiting=1)

    async def scenario() -> None:
        admitted = [asyncio.create_task(hasher.hash(f"c{i}")) for i in range(3)]
        await _until(lambda: gate.running == 2)
        # Dos calculando y uno esperando: el cuarto no entra y no espera.
        with pytest.raises(PasswordHasherBusyError):
            await hasher.hash("sobra")
        gate.opened.set()
        assert await asyncio.gather(*admitted) == ["hash-c0", "hash-c1", "hash-c2"]

    asyncio.run(scenario())
    # Nunca más de dos a la vez: la memoria que reservan está acotada.
    assert gate.peak == 2


def test_al_terminar_vuelve_a_haber_sitio():
    hasher, gate = _gated(max_concurrent=1, max_waiting=0)
    gate.opened.set()

    async def scenario() -> list[str]:
        return [await hasher.hash("uno"), await hasher.hash("dos")]

    assert asyncio.run(scenario()) == ["hash-uno", "hash-dos"]


def test_verify_tambien_cuenta_y_sigue_sin_lanzar_por_un_hash_malo():
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost_kib=64, max_concurrent=1, max_waiting=0)
    assert asyncio.run(hasher.verify("no-es-un-hash", "da-igual")) is False

    gated, gate = _gated(max_concurrent=1, max_waiting=0)

    async def scenario() -> None:
        running = asyncio.create_task(gated.hash("ocupa"))
        await _until(lambda: gate.running == 1)
        with pytest.raises(PasswordHasherBusyError):
            await gated.verify("cualquier-hash", "cualquier-cosa")
        gate.opened.set()
        await running

    asyncio.run(scenario())


def test_la_memoria_de_los_calculos_a_la_vez_cabe_de_sobra_en_la_api():
    """64 MiB por cálculo; la api tiene 1 GiB, del que 192 MiB son del disco temporal."""
    memory_per_hash_mib = 64
    assert MAX_CONCURRENT_HASHES * memory_per_hash_mib <= 128
    assert MAX_WAITING_HASHES >= MAX_CONCURRENT_HASHES


@pytest.mark.parametrize(("concurrent", "waiting"), [(0, 1), (1, -1)])
def test_limites_sin_sentido_se_rechazan(concurrent, waiting):
    with pytest.raises(ValueError, match="cálculo"):
        Argon2PasswordHasher(max_concurrent=concurrent, max_waiting=waiting)
