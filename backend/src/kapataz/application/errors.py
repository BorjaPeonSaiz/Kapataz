"""Errores de la aplicación: lo que no es una regla del dominio, pero la API enseña.

Como los del dominio (``DomainError``), cada uno lleva un ``slug`` estable que
la API traduce a un tipo RFC 9457 (``/problemas/<slug>``). Son de la
aplicación los de los casos de uso (un id que no está en la cuenta, un fichero
que no es un PDF) y los de las barreras de la base de datos, que la unidad de
trabajo traduce desde su SQLSTATE (arquitectura §5.4).
"""


class ApplicationError(Exception):
    """Base de los errores de la aplicación con problema propio en la API."""

    slug: str = "error-de-aplicacion"


class DatabaseRuleError(ApplicationError):
    """Una regla que guarda la base de datos (trigger con SQLSTATE propio) ha saltado.

    La aplicación la comprueba antes; si llega aquí es que dos peticiones se
    han cruzado o que un caso de uso se ha equivocado: la base de datos es la
    última barrera. No lleva el texto de PostgreSQL (S2-03).
    """

    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"Regla de la base de datos ({sqlstate}).")
        self.sqlstate = sqlstate


class IssuedInvoiceImmutableError(DatabaseRuleError):
    """``KZF02``: una factura emitida no se modifica ni se borra; se rectifica (RN-F-02)."""

    slug = "factura-emitida-inmutable"


class BillingRuleError(DatabaseRuleError):
    """Las demás reglas del núcleo fiscal: numeración, fechas, cadena y citas (``KZF``).

    El dominio y los casos de uso ya las cumplen, así que saltar una es un error
    nuestro: un solo problema, con su texto genérico (``docs/08`` §2).
    """

    slug = "regla-de-facturacion-incumplida"


class HistoricalReadOnlyError(DatabaseRuleError):
    """``KZF08`` de RN-F-08: el histórico importado y las extracciones no se modifican."""

    slug = "historico-no-modificable"


class PurchaseReadOnlyError(DatabaseRuleError):
    """``KZC01``: una compra y sus filas no se modifican; solo cambia su proveedor (ADR-036)."""

    slug = "compra-no-modificable"


class PendingActionRuleError(DatabaseRuleError):
    """``KZR04``: el contenido de una propuesta no cambia y su estado solo avanza (RN-04).

    Solo llega aquí si dos peticiones se cruzan sin el bloqueo de la fila o
    un caso de uso se equivoca: el dominio ya lo comprueba antes.
    """

    slug = "cambio-de-estado-de-accion-pendiente-no-permitido"


class ApprovalHistoricalMismatchError(DatabaseRuleError):
    """``KZF08`` de RN-08: aprobado sin su histórico, o histórico de uno no aprobado.

    Es un cambio de estado del documento que no cuadra con su histórico, no un
    intento de modificar el histórico.
    """

    slug = "cambio-de-estado-de-documento-no-permitido"


class QuoteIdentityImmutableError(DatabaseRuleError):
    """``KZQ01``: el número y el cliente de un presupuesto no cambian (ADR-034)."""

    slug = "numero-o-cliente-de-presupuesto-inmutable"


class SentQuoteVersionImmutableError(DatabaseRuleError):
    """``KZQ02``: una versión enviada de un presupuesto y sus líneas no cambian (ADR-034).

    El dominio no lo permite (``Quote.revise`` crea otra versión); si llega
    aquí, dos peticiones se han cruzado o un caso de uso se ha equivocado.
    """

    slug = "version-enviada-inmutable"


class AuditLogAppendOnlyError(DatabaseRuleError):
    """``KZA01``: el registro de eventos solo admite inserciones (ADR-035)."""

    slug = "registro-de-eventos-inmutable"


class DemoLoadFailedError(ApplicationError):
    """Los datos de ejemplo no se han cargado enteros y se han quitado: se puede repetir."""

    slug = "demostracion-no-cargada"


class AccountInUseError(ApplicationError):
    """Otra transacción escribe en la cuenta que se borra y la base de datos ha cortado esta.

    No queda nada a medias: se puede repetir (ADR-039).
    """

    slug = "demostracion-en-uso"
