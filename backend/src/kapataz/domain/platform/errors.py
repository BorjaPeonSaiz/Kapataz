"""Errores de la zona de superadministración (ADR-031)."""

from kapataz.domain.errors import DomainError


class PlatformAccessError(DomainError):
    """No se entra, o la sesión ya no vale. Nunca dice por qué: la API responde 404 (K8)."""

    slug = "sin-acceso-a-la-plataforma"


class PlatformCodeRejectedError(PlatformAccessError):
    """La contraseña era buena y el código no. Hacia fuera es el mismo 404; en el log se
    distingue, porque alguien puede tener ya la contraseña."""


class WrongPlatformCodeError(DomainError):
    """El código que confirma un cambio no vale, ha caducado o ya se usó (K22)."""

    slug = "codigo-de-confirmacion-incorrecto"


class PlatformCodeRequiredError(WrongPlatformCodeError):
    """El cambio sube un límite de IA y no va confirmado: solo se sabe al hacerlo (K22)."""


class InvalidPlatformSettingError(DomainError):
    slug = "ajuste-de-plataforma-no-valido"


class ModelNotAllowedError(DomainError):
    """Un modelo que nadie ha activado con sus precios (RF-SA-02, LLM03)."""

    slug = "modelo-no-permitido"


class ModelNotReviewedError(DomainError):
    """Falta marcar que se han mirado la retención y los cambios del modelo (ADR-005)."""

    slug = "modelo-sin-revisar"


class NoPreviousModelError(DomainError):
    slug = "sin-modelo-anterior"


class LegalPendingError(DomainError):
    """Falta marcar que los pendientes legales están cerrados (RN-13)."""

    slug = "pendientes-legales-sin-confirmar"


class PlatformSubjectNotFoundError(DomainError):
    """La cuenta, el email habilitado o el superadministrador no existe."""

    slug = "no-existe-en-la-plataforma"


class PlatformAdminExistsError(DomainError):
    slug = "superadministrador-ya-existe"
