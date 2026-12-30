"""Errores de cuentas y acceso."""

from kapataz.domain.errors import DomainError


class InvalidEmailError(DomainError):
    slug = "email-no-valido"


class WeakPasswordError(DomainError):
    slug = "contrasena-debil"


class InvalidCredentialsError(DomainError):
    """Mismo error para email inexistente, contraseña mala o email sin verificar.

    Así la respuesta no revela si un email tiene cuenta (ADR-025).
    """

    slug = "credenciales-incorrectas"


class InvalidVerificationLinkError(DomainError):
    """Enlace inexistente, caducado o ya usado: no se distingue cuál."""

    slug = "enlace-no-valido"


class WrongRegistrationPasswordError(DomainError):
    """La contraseña no es la del registro que envió ese enlace (F-02)."""

    slug = "contrasena-del-registro-incorrecta"


class WrongCurrentPasswordError(DomainError):
    """Cambiar la contraseña con la sesión abierta pide la actual (RF-AC-03)."""

    slug = "contrasena-actual-incorrecta"


class WrongSecondFactorCodeError(DomainError):
    """El código no vale, ha caducado o ya se usó: no se distingue cuál (RF-AC-04)."""

    slug = "segundo-factor-incorrecto"


class LoginChallengeExpiredError(DomainError):
    """La sesión a medias ha caducado o se ha anulado: hay que volver a la contraseña."""

    slug = "segundo-factor-caducado"


class SecondFactorStateError(DomainError):
    """Activar uno ya activo, o quitar uno que no lo está: la pestaña va por detrás."""

    slug = "segundo-factor-cambiado"


class SessionNotFoundError(DomainError):
    """No existe, ya está cerrada o es de otra persona (RF-AC-02): no se distingue."""

    slug = "sesion-no-encontrada"


class UserNotFoundError(DomainError):
    """Solo para la CLI de administración; la API nunca lo revela."""

    slug = "usuario-no-encontrado"


class TooManyAttemptsError(DomainError):
    """Límite de intentos (ADR-025). Igual exista o no el email."""

    slug = "demasiados-intentos"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Demasiados intentos.")
        self.retry_after_seconds = retry_after_seconds


class NotAuthenticatedError(DomainError):
    slug = "no-autenticado"


class EmailAlreadyRegisteredError(DomainError):
    """Solo para la CLI de administración; la API nunca lo revela."""

    slug = "email-ya-registrado"


class SubscriptionInactiveError(DomainError):
    """RN-12: sin suscripción activa no se usa la IA."""

    slug = "suscripcion-inactiva"


class AiNoticePendingError(DomainError):
    """RNF-01: falta aceptar el aviso de IA vigente; sin él no se usa la IA."""

    slug = "aviso-de-ia-pendiente"


class AiNoticeChangedError(DomainError):
    """La versión que se acepta no es la vigente: la pestaña enseña un texto viejo."""

    slug = "aviso-de-ia-cambiado"


class TenantNotFoundError(DomainError):
    """No hay ninguna cuenta con ese email o ese id.

    ``Tenant``, como ``TenantAlreadyExistsError``, porque falta el espacio
    aislado de datos; el slug sigue en el lenguaje del usuario.
    """

    slug = "cuenta-no-encontrada"


class DemoSpaceAlreadyExistsError(DomainError):
    """La cuenta ya tiene su espacio de demostración (RF-CF-04): antes hay que vaciarlo."""

    slug = "espacio-de-demostracion-ya-existe"


class DemoSpaceBeingLoadedError(DomainError):
    """Los datos de ejemplo de la cuenta se están cargando en otra petición (RF-CF-04)."""

    slug = "demostracion-cargandose"


class DemoSpaceBeingEmptiedError(DomainError):
    """Los ficheros de la demostración anterior aún no se han borrado del disco (ADR-039).

    Cargarla ahora expondría los nuevos a ese borrado: el espacio tiene siempre el mismo id.
    """

    slug = "demostracion-vaciandose"


class InvalidDemoParentError(DomainError):
    """Solo una cuenta normal o de cortesía tiene espacio de demostración."""

    slug = "espacio-de-demostracion-no-admite-otro"


class TenantAlreadyExistsError(DomainError):
    """Ya hay una cuenta con ese id: dos altas del mismo espacio a la vez."""

    slug = "cuenta-ya-existe"


class DemoSpaceUnavailableError(DomainError):
    """La cuenta no tiene espacio de demostración en el que entrar (RF-CF-04)."""

    slug = "demostracion-no-disponible"


class SpaceChangedError(DomainError):
    """La pestaña cree trabajar en otro espacio que el de la sesión (``docs/08`` §6.2)."""

    slug = "espacio-cambiado"
