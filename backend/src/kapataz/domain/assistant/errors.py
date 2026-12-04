"""Errores del agente.

Los slugs son estables: la API los traduce a ``/problemas/<slug>`` (RFC 9457).
Ninguno lleva el contenido de la propuesta ni datos del usuario.
"""

from kapataz.domain.errors import DomainError


class InvalidToolPolicyError(DomainError):
    """La lista blanca del turno no se puede construir así (una herramienta que no se ofrece)."""

    slug = "politica-de-herramientas-no-valida"


class InvalidPendingActionError(DomainError):
    """La propuesta no se puede representar: un estado imposible, no una decisión del usuario."""

    slug = "accion-pendiente-no-valida"


class PendingActionRejectedError(DomainError):
    """La confirmación no pasa: firma que no cuadra, otra cuenta u otro usuario (ADR-018).

    Un solo error para todos los motivos, sin decir cuál: quien manipula una
    propuesta no aprende nada del rechazo. La verificación falla cerrada.
    """

    slug = "accion-pendiente-rechazada"


class PendingActionExpiredError(DomainError):
    """La propuesta ha caducado: ya no se puede confirmar ni descartar (ADR-018)."""

    slug = "accion-pendiente-caducada"


class PendingActionAlreadyConfirmedError(DomainError):
    """Ya se confirmó: un segundo Confirmar o un doble clic no repite la operación (ADR-018).

    La aplicación lo trata como la misma confirmación y devuelve su resultado.
    """

    slug = "accion-pendiente-ya-confirmada"


class InvalidPendingActionTransitionError(DomainError):
    """El cambio de estado pedido no está permitido desde el estado actual de la propuesta."""

    slug = "cambio-de-estado-de-accion-pendiente-no-permitido"
