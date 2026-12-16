"""Errores del registro de eventos. El slug es estable (RFC 9457, como el resto)."""

from kapataz.domain.errors import DomainError


class InvalidAuditEventError(DomainError):
    """El evento no se puede representar: actor, detalle o tipo fuera de las listas cerradas."""

    slug = "evento-de-auditoria-no-valido"
