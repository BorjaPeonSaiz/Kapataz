"""Error de cursor de los listados paginados, común a documentos, presupuestos y facturas."""

from kapataz.application.errors import ApplicationError


class InvalidCursorError(ApplicationError):
    slug = "cursor-no-valido"
