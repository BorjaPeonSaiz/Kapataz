"""Qué regla de la base de datos ha saltado, sin el texto de PostgreSQL.

Los triggers de las migraciones lanzan códigos propios de la clase ``KZ``
(arquitectura §5.4). La unidad de trabajo traduce los que tienen problema
propio a errores de la aplicación con su slug (``application.errors``); el
resto sigue como error de la base de datos, que es un fallo del programa.

Del mensaje solo se lee la etiqueta de la regla con la que empiezan los
mensajes de nuestros triggers (``RN-08:``, ``RN-F-08:``), que las migraciones
escriben a mano y no llevan datos. El resto del texto no se lee nunca: en
otros errores puede citar la fila rechazada (S2-03).
"""

import re
from typing import Final

from sqlalchemy.exc import DBAPIError

from kapataz.application.errors import (
    ApprovalHistoricalMismatchError,
    AuditLogAppendOnlyError,
    BillingRuleError,
    DatabaseRuleError,
    HistoricalReadOnlyError,
    IssuedInvoiceImmutableError,
    PendingActionRuleError,
    PurchaseReadOnlyError,
    QuoteIdentityImmutableError,
    SentQuoteVersionImmutableError,
)

# Migración 0003: factura emitida inmutable (RN-F-02).
ISSUED_INVOICE_IMMUTABLE: Final = "KZF02"
# Migración 0005: histórico de solo lectura y alta atada a un documento
# aprobado (RN-F-08), y aprobado si y solo si tiene histórico (RN-08).
HISTORICAL_RULES: Final = "KZF08"
# Migración 0017: contenido inmutable y transiciones de las propuestas (RN-04).
PENDING_ACTION_RULES: Final = "KZR04"
# Migración 0019: número y cliente de un presupuesto, versión enviada y sus
# líneas (ADR-034), y registro de eventos solo de inserción (ADR-035).
QUOTE_IDENTITY: Final = "KZQ01"
SENT_QUOTE_VERSION: Final = "KZQ02"
AUDIT_LOG_APPEND_ONLY: Final = "KZA01"
# Migración 0028: compras de solo lectura (ADR-036).
PURCHASE_READ_ONLY: Final = "KZC01"
# Migraciones 0003, 0021 y 0022: TRUNCATE de una tabla fiscal (KZF00), numeración
# (KZF01), rectificada no emitida (KZF03), fecha de expedición (KZF04), cadena de
# registros (KZF07), cobro de una no emitida (KZF10) y fase anterior no emitida
# (KZF12).
BILLING_RULES: Final = ("KZF00", "KZF01", "KZF03", "KZF04", "KZF07", "KZF10", "KZF12")
_SIMPLE_RULES: Final[dict[str, type[DatabaseRuleError]]] = {
    ISSUED_INVOICE_IMMUTABLE: IssuedInvoiceImmutableError,
    PENDING_ACTION_RULES: PendingActionRuleError,
    QUOTE_IDENTITY: QuoteIdentityImmutableError,
    SENT_QUOTE_VERSION: SentQuoteVersionImmutableError,
    AUDIT_LOG_APPEND_ONLY: AuditLogAppendOnlyError,
    PURCHASE_READ_ONLY: PurchaseReadOnlyError,
    **dict.fromkeys(BILLING_RULES, BillingRuleError),
}
# KZF08 lleva dos reglas: la etiqueta del mensaje dice cuál.
_APPROVAL_RULE: Final = "RN-08"

_RULE_TAG = re.compile(r"(RN(?:-F)?-\d{2}):")


def sqlstate_of(error: BaseException) -> str | None:
    """El SQLSTATE de un error de SQLAlchemy sobre asyncpg o psycopg; None si no hay."""
    source = error.orig if isinstance(error, DBAPIError) else error
    for attribute in ("sqlstate", "pgcode"):
        value = getattr(source, attribute, None)
        if isinstance(value, str) and value:
            return value
    return None


def rule_of(error: BaseException) -> str | None:
    """La regla con la que empieza el mensaje de un trigger propio (``RN-F-02``); None si no.

    El mensaje principal está en el error del driver: asyncpg lo da en
    ``message`` (encadenado al de SQLAlchemy) y psycopg en
    ``diag.message_primary``. Solo se devuelve la etiqueta.
    """
    source = error.orig if isinstance(error, DBAPIError) else error
    for candidate in (source, getattr(source, "__cause__", None)):
        if candidate is None:
            continue
        diagnostics = getattr(candidate, "diag", None)
        for message in (
            getattr(candidate, "message", None),
            getattr(diagnostics, "message_primary", None),
        ):
            if isinstance(message, str) and (match := _RULE_TAG.match(message)):
                return match.group(1)
    return None


def database_rule_error(error: BaseException) -> DatabaseRuleError | None:
    """El error de la aplicación de una regla de la base de datos con problema propio.

    None si el SQLSTATE no es de esas reglas: sigue como error inesperado.
    """
    sqlstate = sqlstate_of(error)
    if sqlstate is None:
        return None
    if (rule := _SIMPLE_RULES.get(sqlstate)) is not None:
        return rule(sqlstate)
    if sqlstate == HISTORICAL_RULES:
        if rule_of(error) == _APPROVAL_RULE:
            return ApprovalHistoricalMismatchError(sqlstate)
        return HistoricalReadOnlyError(sqlstate)
    return None
