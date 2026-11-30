"""Hash de contraseñas con Argon2id (ADR-025), con argon2-cffi."""

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

from kapataz.application.ports.security import PasswordHasherBusyError

# F-04: cada cálculo reserva memory_cost (64 MiB por defecto) mientras dura.
# Como mucho dos a la vez (128 MiB del 1 GiB de la api, docker-compose.yml) y
# seis más esperando turno, que tardan poco más de lo que tardan los de
# delante. Del noveno en adelante, 429 al momento.
MAX_CONCURRENT_HASHES = 2
MAX_WAITING_HASHES = 6


class Argon2PasswordHasher:
    """Parámetros por defecto de argon2-cffi (perfil RFC 9106 de poca memoria).

    El cálculo es deliberadamente costoso: corre en su propio grupo de hilos,
    para no bloquear el bucle de eventos, y ese grupo limita cuántos van a la
    vez. Si ya hay demasiados en marcha o esperando, lanza
    ``PasswordHasherBusyError`` sin calcular nada (F-04): sin ese límite, una
    ráfaga de inicios de sesión agota la memoria de la api.
    """

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost_kib: int = 65536,
        max_concurrent: int = MAX_CONCURRENT_HASHES,
        max_waiting: int = MAX_WAITING_HASHES,
    ) -> None:
        if max_concurrent < 1 or max_waiting < 0:
            msg = "Hace falta al menos un cálculo a la vez y una espera no negativa."
            raise ValueError(msg)
        self._hasher = PasswordHasher(
            time_cost=time_cost, memory_cost=memory_cost_kib, parallelism=4, type=Type.ID
        )
        self._executor = ThreadPoolExecutor(max_workers=max_concurrent, thread_name_prefix="argon2")
        self._capacity = max_concurrent + max_waiting
        self._admitted = 0
        # Las pruebas llaman desde varios bucles de eventos y hilos.
        self._lock = threading.Lock()

    async def hash(self, plain: str) -> str:
        return await self._run(self._hasher.hash, plain)

    async def verify(self, password_hash: str, plain: str) -> bool:
        return await self._run(self._verify, password_hash, plain)

    def _verify(self, password_hash: str, plain: str) -> bool:
        try:
            return self._hasher.verify(password_hash, plain)
        except (VerificationError, InvalidHashError):
            return False

    async def _run[T](self, function: Callable[..., T], *args: str) -> T:
        with self._lock:
            if self._admitted >= self._capacity:
                raise PasswordHasherBusyError
            self._admitted += 1
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor, function, *args)
        finally:
            with self._lock:
                self._admitted -= 1
