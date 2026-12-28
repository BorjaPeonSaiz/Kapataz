"""Sustitución de la contraseña de un usuario, común a todo caso de uso que la cambie.

La usan la recuperación por email, el cambio con la sesión abierta (RF-AC-03)
y la verificación. Es el único sitio que escribe ``users.password_hash``
después del alta.
"""

from datetime import datetime

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import UserId


async def replace_password(
    uow: UnitOfWork, user_id: UserId, password_hash: str, *, now: datetime
) -> None:
    """Fija la contraseña y anula sesiones, entradas a medias y enlaces, sin confirmar.

    Quien conocía la contraseña anterior, o robó una cookie con ella, se queda
    fuera en la misma transacción (ADR-025). El usuario vuelve a iniciar sesión.
    El segundo factor sigue como estaba.
    """
    await uow.accounts.set_password_hash(user_id, password_hash)
    await uow.accounts.revoke_all_sessions(user_id, now)
    await uow.accounts.delete_login_challenges(user_id)
    await uow.accounts.close_password_resets(user_id, now)
