"""¿Propio o de un proveedor? La comprobación del emisor por NIF (RN-14, ADR-036).

Que un documento sea propio o de un proveedor no lo decide solo el
clasificador: se comparan el NIF del emisor y el del destinatario que se
extrajeron con el NIF del profesional («Mis datos»). Si no casan con la clase
propuesta, o no se pueden comparar, el documento es de «emisor dudoso» y lo
decide el usuario en la revisión. La tabla completa está en ADR-036:

- Con el profesional sin NIF registrado, todo documento es dudoso.
- Propio: coincide si el emisor tiene el NIF del profesional; si no se lee o
  es otro, es dudoso.
- De un proveedor: coincide si el emisor tiene otro NIF y el destinatario, si
  consta, el del profesional. Es dudoso si el NIF del emisor no se lee, si es
  el del profesional o si el destinatario tiene otro.

Un destinatario sin NIF no es dudoso: muchos albaranes no lo llevan.

Los NIF se comparan con ``domestic_tax_id``: sin separadores, en mayúsculas y
sin el prefijo «ES» de un NIF-IVA español. No se valida su control: un NIF mal
leído no coincide con el del profesional, y eso es dudoso en un documento
propio, pero en uno de un proveedor cuenta como «otro NIF».
"""

from enum import StrEnum

from kapataz.domain.customers.tax_id import TaxId, domestic_tax_id


class DocumentSide(StrEnum):
    """De quién es el documento según su clase: del profesional o de un proveedor."""

    OWN = "own"
    SUPPLIER = "supplier"


class IssuerDoubt(StrEnum):
    """Por qué no está claro si el documento es propio o de un proveedor.

    ``NO_PROFESSIONAL_TAX_ID`` es la única que se resuelve en «Mis datos»: la
    revisión lo dice con su enlace (``docs/10-diseno-compras.md`` §6).
    """

    NO_PROFESSIONAL_TAX_ID = "no_professional_tax_id"
    ISSUER_TAX_ID_MISSING = "issuer_tax_id_missing"
    ISSUER_IS_NOT_PROFESSIONAL = "issuer_is_not_professional"
    ISSUER_IS_PROFESSIONAL = "issuer_is_professional"
    RECIPIENT_IS_NOT_PROFESSIONAL = "recipient_is_not_professional"


def issuer_doubt(
    side: DocumentSide,
    *,
    issuer_tax_id: str | None,
    recipient_tax_id: str | None,
    professional_tax_id: TaxId | None,
) -> IssuerDoubt | None:
    """El motivo de duda del emisor, o None si los NIF casan con ``side`` (RN-14).

    ``issuer_tax_id`` y ``recipient_tax_id`` son los NIF tal como se
    extrajeron (None si no se leyeron); ``professional_tax_id``, el de «Mis
    datos». Con el profesional sin NIF, todo documento es dudoso, también los
    propios (ADR-036, «Decisiones de la fase 1», 1).
    """
    if professional_tax_id is None:
        return IssuerDoubt.NO_PROFESSIONAL_TAX_ID
    if issuer_tax_id is None:
        return IssuerDoubt.ISSUER_TAX_ID_MISSING
    professional = professional_tax_id.value
    issuer_is_professional = domestic_tax_id(issuer_tax_id) == professional
    if side is DocumentSide.OWN:
        return None if issuer_is_professional else IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL
    if issuer_is_professional:
        return IssuerDoubt.ISSUER_IS_PROFESSIONAL
    if recipient_tax_id is not None and domestic_tax_id(recipient_tax_id) != professional:
        return IssuerDoubt.RECIPIENT_IS_NOT_PROFESSIONAL
    return None
