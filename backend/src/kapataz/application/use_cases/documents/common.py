"""Lo común a los casos de uso de la ingesta: errores propios y la carga del documento."""

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.tax_id import TaxId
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


class SupplierNotFoundError(ApplicationError):
    """El proveedor elegido no existe en la cuenta, o es de otra (RN-10): no se distingue."""

    slug = "proveedor-no-encontrado"


class SupplierMismatchError(ApplicationError):
    """RF-CM-02: como ``CustomerMismatchError``, con el NIF del proveedor."""

    slug = "proveedor-no-coincide"


class PartyNotAllowedError(ApplicationError):
    """Una compra se enlaza con un proveedor y un documento propio, con un cliente (RN-14)."""

    slug = "parte-no-corresponde"


class QuickConfirmNotAllowedError(ApplicationError):
    """RF-IN-06: el documento ya no se puede confirmar desde su resumen; hay que revisarlo."""

    slug = "confirmacion-rapida-no-admitida"


async def check_duplicate(uow: UnitOfWork, document: SourceDocument) -> SourceDocument:
    """El documento con su posible duplicado buscado ahora (RF-IN-05)."""
    if not document.is_in_review:
        return document
    return document.with_duplicate(await uow.documents.find_duplicate(document))


async def recheck(uow: UnitOfWork, document: SourceDocument) -> SourceDocument:
    """El documento con lo que depende de otros datos de la cuenta, mirado ahora.

    Su posible duplicado y si el emisor casa con «Mis datos» (RN-14).
    """
    if not document.is_in_review:
        return document
    checked = document.with_issuer_checked(await professional_tax_id(uow))
    return await check_duplicate(uow, checked)


async def professional_tax_id(uow: UnitOfWork) -> TaxId | None:
    """El NIF de «Mis datos», con el que se comprueba quién emite un documento (RN-14)."""
    professional = await uow.professional.get()
    return None if professional is None else professional.tax_id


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
