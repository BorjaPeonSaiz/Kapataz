"""Lo común a los casos de uso de la ingesta: errores propios y la carga del documento."""

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


class DocumentNotFoundError(ApplicationError):
    """No hay documento con ese id en la cuenta. Uno de otra cuenta tampoco existe (RN-10)."""

    slug = "documento-no-encontrado"


class CustomerNotFoundError(ApplicationError):
    """El cliente elegido no existe en la cuenta, o es de otra (RN-10): no se distingue."""

    slug = "cliente-no-encontrado"


class CustomerMismatchError(ApplicationError):
    """RF-IN-08: con un NIF válido en el documento, el cliente es el de ese NIF.

    Elegir otro cliente con otro NIF juntaría a dos personas distintas.
    """

    slug = "cliente-no-coincide"


async def document_for_update(uow: UnitOfWork, document_id: SourceDocumentId) -> SourceDocument:
    """El documento bloqueado hasta el final de la transacción, o ``DocumentNotFoundError``."""
    document = await uow.documents.get_for_update(document_id)
    if document is None:
        raise DocumentNotFoundError("El documento no existe.")
    return document


async def require_active_subscription(subscriptions: SubscriptionPort, tenant_id: TenantId) -> None:
    """RN-12: sin suscripción activa se ven los documentos, pero no se sube ni se cambia nada."""
    if not await subscriptions.is_active(tenant_id):
        raise SubscriptionInactiveError("Suscripción inactiva.")
