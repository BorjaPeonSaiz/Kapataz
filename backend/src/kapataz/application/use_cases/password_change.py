"""Sustitución de la contraseña de un usuario, común a todo caso de uso que la cambie.

Hoy la usa la verificación del email (F-02). El cambio de contraseña y la
recuperación por email (RF-AC-03, Bloque 10) deben pasar también por aquí: es
el único sitio que escribe ``users.password_hash`` después del alta.
"""

from datetime import datetime

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import UserId


async def replace_password(
    uow: UnitOfWork, user_id: UserId, password_hash: str, *, now: datetime
) -> None:
    """Fija la contraseña y revoca todas las sesiones del usuario, sin confirmar.

    Quien conocía la contraseña anterior, o robó una cookie con ella, se queda
    fuera en la misma transacción (ADR-025). El usuario vuelve a iniciar sesión.
    """
    await uow.accounts.set_password_hash(user_id, password_hash)
    await uow.accounts.revoke_all_sessions(user_id, now)
