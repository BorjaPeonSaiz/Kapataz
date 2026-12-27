"""Errores de cuentas y acceso."""

from kapataz.domain.errors import DomainError


class InvalidEmailError(DomainError):
    slug = "email-no-valido"


class WeakPasswordError(DomainError):
    slug = "contrasena-debil"


class RegistrationClosedError(DomainError):
    """RN-13: con el registro cerrado solo se registran los emails habilitados."""

    slug = "registro-cerrado"


class InvalidCredentialsError(DomainError):
    """Mismo error para email inexistente, contraseña mala o email sin verificar.

    Así la respuesta no revela si un email tiene cuenta (ADR-025).
    """

    slug = "credenciales-incorrectas"


class InvalidVerificationLinkError(DomainError):
    """Enlace inexistente, caducado o ya usado: no se distingue cuál."""

    slug = "enlace-no-valido"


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
    """La cuenta ya tiene su espacio de demostración (RF-CF-04).

    Vaciarlo o sustituirlo es tarea de la función de mantenimiento.
    """

    slug = "espacio-de-demostracion-ya-existe"


class InvalidDemoParentError(DomainError):
    """Solo una cuenta normal tiene espacio de demostración."""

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
