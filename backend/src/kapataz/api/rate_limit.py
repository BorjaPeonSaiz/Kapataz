"""Límite de ritmo por usuario en la propia ruta (P10, S6-15).

Una dependencia de FastAPI, no un middleware: las rutas que protege no leen
un cuerpo grande ni abren un flujo, así que basta con mirar al usuario ya
autenticado antes de hacer nada. Con el cupo gastado, 429
``/problemas/demasiadas-peticiones`` con ``Retry-After``.

El contador es del proceso (uvicorn corre con uno solo, Dockerfile) y solo
guarda el usuario y unas horas.
"""

import math
import time
from collections import deque
from collections.abc import Callable
from typing import Final

from fastapi import HTTPException

from kapataz.domain.accounts.model import UserId

MINUTE_SECONDS: Final = 60.0


class UserRateLimit:
    """Como mucho ``rate`` peticiones por usuario en cada ventana deslizante."""

    def __init__(
        self,
        rate: int,
        window_seconds: float = MINUTE_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if rate < 1 or window_seconds <= 0:
            msg = "El límite de ritmo es positivo."
            raise ValueError(msg)
        self._rate = rate
        self._window = window_seconds
        self._monotonic = monotonic
        self._taken: dict[UserId, deque[float]] = {}

    def take(self, user_id: UserId) -> None:
        """Gasta una petición de ``user_id``, o 429 hasta que salga la más antigua."""
        now = self._monotonic()
        limit = now - self._window
        # Olvida a quien no tiene nada en la ventana: la memoria queda acotada.
        for user in [u for u, times in self._taken.items() if times[-1] <= limit]:
            del self._taken[user]
        taken = self._taken.setdefault(user_id, deque())
        while taken and taken[0] <= limit:
            taken.popleft()
        if len(taken) >= self._rate:
            retry_after = max(1, math.ceil(taken[0] + self._window - now))
            raise HTTPException(status_code=429, headers={"Retry-After": str(retry_after)})
        taken.append(now)
